"""Manufacturing OEE Anomaly Investigation nodes (Application Layer, zero kernel coupling).

Demonstrates a realistic shop-floor decision chain using standard Harness Runtime
primitives only (JSON DSL + BSP parallel fan-out + merge_dict + conditional routing
+ interrupt/resume + time-travel fork + normalized diff + batch eval):

    ingest_telemetry
      ├──▶ check_availability ─┐
      ├──▶ check_performance  ─┼──▶ synthesize_root_cause
      └──▶ check_quality      ─┘            │
                                    ┌───────┴────────┐
                              (low risk)       (high risk)
                                    ▼                ▼
                              apply_tuning    shift_approval (interrupt)
                                    │                │
                                    │          approval_gate
                                    │           ┌────┴────┐
                                    │       (approved) (rejected)
                                    │           ▼         ▼
                                    │   dispatch_workorder log_rejected
                                    └───────────┴─────────┴──▶ END
"""

from __future__ import annotations

import re
from typing import Any

# Deterministic factory floor telemetry fixtures (Availability, Performance, Quality)
LINE_SCENARIOS: dict[str, dict[str, Any]] = {
    "LINE-3": {
        "line_id": "LINE-3",
        "equipment": "CNC-03 五轴加工中心",
        "shift": "夜班 B",
        "target_oee": 85.0,
        "planned_min": 480.0,
        "downtime_min": 132.0,
        "alarm_code": "ALM-407",
        "alarm_text": "主轴轴承温升超限 (88.4°C > 75°C) + 振动 RMS 7.8 mm/s",
        "ideal_cycle_sec": 42.0,
        "actual_cycle_sec": 44.1,
        "total_units": 470,
        "defect_units": 6,
        "defect_mode": "零星表面划痕",
        "spindle_temp_c": 88.4,
        "vibration_rms": 7.8,
    },
    "LINE-1": {
        "line_id": "LINE-1",
        "equipment": "SMT-01 高速贴片线",
        "shift": "白班 A",
        "target_oee": 85.0,
        "planned_min": 480.0,
        "downtime_min": 14.0,
        "alarm_code": "WRN-112",
        "alarm_text": "供料器进给节拍偏慢，无停机故障",
        "ideal_cycle_sec": 12.0,
        "actual_cycle_sec": 15.8,
        "total_units": 1760,
        "defect_units": 11,
        "defect_mode": "轻微偏移（可自校准）",
        "spindle_temp_c": 46.2,
        "vibration_rms": 1.4,
    },
    "LINE-2": {
        "line_id": "LINE-2",
        "equipment": "INJ-02 精密注塑单元",
        "shift": "中班 C",
        "target_oee": 85.0,
        "planned_min": 480.0,
        "downtime_min": 22.0,
        "alarm_code": "QAL-209",
        "alarm_text": "批次尺寸超差/缩水率激增（原料批次 LOT-2612B）",
        "ideal_cycle_sec": 24.0,
        "actual_cycle_sec": 24.8,
        "total_units": 1105,
        "defect_units": 168,
        "defect_mode": "壁厚缩水与飞边超标",
        "spindle_temp_c": 54.0,
        "vibration_rms": 1.9,
    },
}


def _pick_scenario(state: dict[str, Any]) -> dict[str, Any]:
    raw_line = str(state.get("line_id") or "").strip().upper()
    raw_q = str(state.get("question") or "").strip().upper()
    combined = f"{raw_line} {raw_q}"
    for key in ("LINE-1", "LINE-2", "LINE-3"):
        if key in combined or key.replace("-", "") in combined:
            return dict(LINE_SCENARIOS[key])
    if any(k in combined for k in ("贴片", "SMT", "节拍", "速度", "性能")):
        return dict(LINE_SCENARIOS["LINE-1"])
    if any(k in combined for k in ("注塑", "INJ", "良率", "报废", "缺陷", "缩水")):
        return dict(LINE_SCENARIOS["LINE-2"])
    return dict(LINE_SCENARIOS["LINE-3"])


def ingest_telemetry(state: dict[str, Any], ctx: Any = None) -> dict[str, Any]:
    """Superstep 0: normalize shop-floor telemetry and compute headline OEE."""
    sc = _pick_scenario(state)
    # Allow explicit counterfactual overrides via state['telemetry'] (used by Fork/Eval)
    overrides = state.get("telemetry")
    if isinstance(overrides, dict) and overrides:
        sc.update(overrides)

    planned = max(1.0, float(sc["planned_min"]))
    downtime = max(0.0, min(planned, float(sc["downtime_min"])))
    run_min = planned - downtime
    avail = round((run_min / planned) * 100.0, 2)

    ideal_c = max(0.1, float(sc["ideal_cycle_sec"]))
    actual_c = max(ideal_c, float(sc["actual_cycle_sec"]))
    perf = round(min(100.0, (ideal_c / actual_c) * 100.0), 2)

    total_u = max(1, int(sc["total_units"]))
    defect_u = max(0, min(total_u, int(sc["defect_units"])))
    qual = round(((total_u - defect_u) / total_u) * 100.0, 2)

    oee = round((avail / 100.0) * (perf / 100.0) * (qual / 100.0) * 100.0, 2)
    target = float(sc["target_oee"])
    gap = round(oee - target, 2)

    telemetry = {
        **sc,
        "availability_pct": avail,
        "performance_pct": perf,
        "quality_pct": qual,
        "oee_pct": oee,
        "oee_gap_pct": gap,
    }
    line = (
        f"[遥测采集] {sc['line_id']} ({sc['equipment']}) OEE={oee:.1f}% "
        f"(目标 {target:.0f}%, 偏差 {gap:+.1f}%) | "
        f"A={avail:.1f}% P={perf:.1f}% Q={qual:.1f}% | 告警={sc['alarm_code']}"
    )
    return {
        "line_id": sc["line_id"],
        "telemetry": telemetry,
        "oee_pct": oee,
        "log": [line],
    }


def check_availability(state: dict[str, Any], ctx: Any = None) -> dict[str, Any]:
    """Parallel branch 1: inspect downtime, spindle temperature & vibration."""
    t = state.get("telemetry") or {}
    avail = float(t.get("availability_pct", 100.0))
    down = float(t.get("downtime_min", 0.0))
    temp = float(t.get("spindle_temp_c", 45.0))
    vib = float(t.get("vibration_rms", 1.5))

    loss = round(max(0.0, 95.0 - avail), 2)
    severe = avail < 82.0 or temp > 75.0 or vib > 5.0
    finding = (
        f"非计划停机 {down:.0f} 分钟（稼动率 {avail:.1f}%），主轴温度 {temp:.1f}°C、振动 {vib:.1f} mm/s，"
        + ("存在轴承过热磨损与强制停线风险。" if severe else "设备运行状态稳定，无显著机械异常。")
    )
    return {
        "diagnostics": {
            "availability": {
                "pillar": "Availability",
                "score_pct": avail,
                "loss_pts": loss,
                "severity": "critical" if severe else "ok",
                "finding": finding,
                "evidence": f"{t.get('alarm_code', '')}: {t.get('alarm_text', '')}",
            }
        },
        "log": [f"[稼动率诊断] A={avail:.1f}% severity={'critical' if severe else 'ok'}"],
    }


def check_performance(state: dict[str, Any], ctx: Any = None) -> dict[str, Any]:
    """Parallel branch 2: inspect cycle time drift and micro-stops."""
    t = state.get("telemetry") or {}
    perf = float(t.get("performance_pct", 100.0))
    ideal_c = float(t.get("ideal_cycle_sec", 20.0))
    actual_c = float(t.get("actual_cycle_sec", 20.0))
    drift_pct = round(((actual_c - ideal_c) / max(ideal_c, 0.1)) * 100.0, 1)

    loss = round(max(0.0, 95.0 - perf), 2)
    degraded = perf < 85.0
    finding = (
        f"实际节拍 {actual_c:.1f}s vs 理论 {ideal_c:.1f}s（漂移 +{drift_pct:.1f}%，性能率 {perf:.1f}%），"
        + ("供料器速度漂移显著，建议复核供料与节拍；调参需设备验证与人工授权。" if degraded else "节拍接近理论值，无明显速度损失。")
    )
    return {
        "diagnostics": {
            "performance": {
                "pillar": "Performance",
                "score_pct": perf,
                "loss_pts": loss,
                "severity": "warning" if degraded else "ok",
                "finding": finding,
                "evidence": f"cycle={actual_c:.1f}s/{ideal_c:.1f}s (+{drift_pct:.1f}%)",
            }
        },
        "log": [f"[性能率诊断] P={perf:.1f}% severity={'warning' if degraded else 'ok'}"],
    }


def check_quality(state: dict[str, Any], ctx: Any = None) -> dict[str, Any]:
    """Parallel branch 3: inspect yield, scrap rate & batch defect mode."""
    t = state.get("telemetry") or {}
    qual = float(t.get("quality_pct", 100.0))
    defects = int(t.get("defect_units", 0))
    total = max(1, int(t.get("total_units", 1)))
    scrap_pct = round((defects / total) * 100.0, 2)

    loss = round(max(0.0, 98.0 - qual), 2)
    severe = qual < 93.0
    finding = (
        f"不良品 {defects}/{total} 件（良率 {qual:.1f}%，不良率 {scrap_pct:.2f}%，缺陷：{t.get('defect_mode', '无')}），"
        + ("已突破 7% 批次红线，需立即隔离批次并通知品保复检。" if severe else "良率处于受控区间。")
    )
    return {
        "diagnostics": {
            "quality": {
                "pillar": "Quality",
                "score_pct": qual,
                "loss_pts": loss,
                "severity": "critical" if severe else "ok",
                "finding": finding,
                "evidence": f"scrap={scrap_pct:.2f}% ({t.get('defect_mode', '')})",
            }
        },
        "log": [f"[良率诊断] Q={qual:.1f}% severity={'critical' if severe else 'ok'}"],
    }


def synthesize_root_cause(state: dict[str, Any], ctx: Any = None) -> dict[str, Any]:
    """Identify the loss pillar and a simulated corrective plan, never PLC execution."""
    t = state.get("telemetry") or {}
    diags = state.get("diagnostics") or {}

    ranked = sorted(
        diags.items(),
        key=lambda kv: float((kv[1] or {}).get("loss_pts", 0.0)),
        reverse=True,
    )
    primary_key, primary = ranked[0] if ranked else ("availability", {})
    loss_pts = float(primary.get("loss_pts", 0.0))
    severity = str(primary.get("severity", "ok"))

    if primary_key == "availability" and severity == "critical":
        root_cause = f"主轴轴承过热与高频振动引发计划外停机（{t.get('alarm_code')}）"
        action_type = "stop_and_repair"
        risk_level = "high"
        plan = (
            f"[模拟建议] 停机锁定 {t.get('line_id')}，生成维修工单更换主轴前端轴承并复测振动 ≤ 2.5 mm/s，"
            "示例预估恢复稼动率 +22% / OEE +19%，并非真实设备效果承诺。"
        )
    elif primary_key == "quality" and severity == "critical":
        root_cause = f"来料批次异常导致注塑良率暴跌（{t.get('alarm_code')}）"
        action_type = "qa_batch_hold"
        risk_level = "high"
        plan = (
            f"[模拟建议] 冻结 {t.get('line_id')} 当前在制品批次，生成 QA 隔离与供应商复检工单，"
            "切换备用合格原料批次，示例预估良率至 98%+，并非真实设备效果承诺。"
        )
    elif primary_key == "performance" and loss_pts >= 8.0:
        root_cause = f"供料器进给节拍漂移导致产能损失（{t.get('alarm_code')}）"
        action_type = "simulate_tuning"
        risk_level = "low"
        plan = (
            f"仅模拟 {t.get('line_id')} 供料节拍复核与调参建议，不连接或下发 PLC；"
            "真实改参必须依据设备规程、验证限幅与回滚方案，并经授权人员审批。"
        )
    else:
        primary_key = "normal"
        root_cause = "产线 OEE 处于正常波动区间，无严重单点根因"
        action_type = "monitor_only"
        risk_level = "low"
        plan = f"保持 {t.get('line_id')} 正常生产并持续监测下一班次基线。"

    approval_prompt = (
        f"产线 {t.get('line_id')}（{t.get('equipment')}）OEE 跌至 {t.get('oee_pct')}%（目标 {t.get('target_oee')}%）\n"
        f"- 识别主根因：{root_cause}\n"
        f"- 拟模拟高风险处置（停线/隔离工单）：{plan}\n"
        "请值班主管确认：点击「批准」模拟派发工单，点击「拒绝」仅记录观察；示例不操作真实产线。"
    )
    summary = (
        f"[根因研判] 主损失={primary_key} (损失 {loss_pts:.1f}pt) | 风险={risk_level} | "
        f"动作={action_type} | {root_cause}"
    )
    return {
        "primary_pillar": primary_key,
        "root_cause": root_cause,
        "action_type": action_type,
        "risk_level": risk_level,
        "recommended_plan": plan,
        "approval_prompt": approval_prompt,
        "log": [summary],
    }


def route_by_risk(state: dict[str, Any]) -> str:
    """Conditional edge router after synthesize_root_cause."""
    risk = state.get("risk_level")
    if risk not in {"high", "low"}:
        raise ValueError("OEE risk_level must be high or low")
    return "high_risk" if risk == "high" else "low_risk"


def approval_gate(state: dict[str, Any], ctx: Any = None) -> dict[str, Any]:
    """Post-interrupt router anchor recording supervisor decision."""
    dec = str(state.get("decision") or "rejected")
    return {"log": [f"[主管审批闸门] 审批结果={dec}"]}


def route_approval(state: dict[str, Any]) -> str:
    return "approved" if state.get("decision") == "approved" else "rejected"


def dispatch_workorder(state: dict[str, Any], ctx: Any = None) -> dict[str, Any]:
    """High-risk approved path: simulate a maintenance / QA workorder."""
    t = state.get("telemetry") or {}
    line_id = str(state.get("line_id") or t.get("line_id") or "LINE-3")
    code = str(t.get("alarm_code") or "OEE")
    wo_id = f"WO-{line_id.replace('-', '')}-{re.sub(r'[^A-Z0-9]', '', code)}"
    msg = (
        f"[模拟] 已生成高优先级工单 **{wo_id}**（{line_id} / {state.get('action_type')}，未派发至外部系统）："
        f"{state.get('recommended_plan')}"
    )
    return {
        "workorder_id": wo_id,
        "outcome": "workorder_dispatched",
        "answer": msg,
        "log": [f"[模拟工单] {wo_id} 已生成，未操作真实产线"],
    }


def apply_tuning(state: dict[str, Any], ctx: Any = None) -> dict[str, Any]:
    """Observe or simulate tuning, with no PLC connection.

    ``auto_tuned`` is the legacy Eval code for simulated tuning, not proof of a
    physical side effect. Historical ``auto_tune_plc`` checkpoints receive the
    same simulation-only output for compatibility.
    """
    if state.get("risk_level") != "low":
        raise ValueError("OEE apply_tuning requires low risk")
    line_id = str(state.get("line_id") or "LINE-1")
    action = state.get("action_type")
    if action == "monitor_only":
        return {
            "workorder_id": "NONE",
            "outcome": "monitoring_only",
            "answer": f"仅观察 {line_id}，未调参、未连接或下发 PLC：{state.get('recommended_plan')}",
            "log": [f"[持续观察] {line_id} 无调参动作"],
        }
    if action not in {"simulate_tuning", "auto_tune_plc"}:
        raise ValueError("OEE apply_tuning requires a supported action_type")
    msg = f"[模拟调参] {line_id} 仅生成建议，未连接或下发 PLC：{state.get('recommended_plan')}"
    return {
        "workorder_id": "NONE",
        "outcome": "auto_tuned",
        "answer": msg,
        "log": [f"[模拟调参] {line_id} 无真实 PLC 副作用"],
    }


def log_rejected(state: dict[str, Any], ctx: Any = None) -> dict[str, Any]:
    """High-risk rejected path: keep line running and log audit record."""
    line_id = str(state.get("line_id") or "LINE-3")
    msg = f"主管已拒绝停线/隔离工单（{line_id}），维持当前生产并升级为重点巡检项。"
    return {
        "workorder_id": "NONE",
        "outcome": "supervisor_rejected",
        "answer": msg,
        "log": [f"[审批拒绝] {line_id} 未派发工单"],
    }
