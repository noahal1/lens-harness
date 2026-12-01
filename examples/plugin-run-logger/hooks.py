"""run-logger hooks: dsh-style reversible registrations.

pre_run(payload) -> dict | None   payload patch merged into run inputs
post_run(record) -> dict | None   annotate the run record
"""

LOG: list[dict] = []


def pre_run(payload):
    LOG.append({"event": "pre_run", "inputs": payload})
    return None   # no patch — observers should not mutate


def post_run(record):
    LOG.append({"event": "post_run", "run_id": record.get("run_id"),
                "status": record.get("status")})
    return {"logged": True}
