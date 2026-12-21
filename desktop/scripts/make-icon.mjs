#!/usr/bin/env node
// make-icon.mjs — generate the lens-harness desktop app icon (PNG + ICO).
//
// Zero dependencies: only Node's built-in zlib / fs / path / url modules.
//
// The design is a direct rasterization of `lens_harness/web/favicon.svg`
// (a 64x64 viewBox: dark rounded square, a white input line, a white triangle
// outline, and three coloured output lines).  Everything is drawn in viewBox
// units and scaled to the target pixel size.
//
// Supersampling / antialiasing
// ----------------------------
// Each target size is rendered at 4x (e.g. 256px -> 1024x1024) with hard
// per-sample coverage tests, then box-downsampled 4x4 back to the target size.
// The downsample averages PREMULTIPLIED colour (rgb*a, a) and only then divides
// by the mean alpha, which is the correct way to average partly transparent
// pixels (no dark fringes around the rounded corners).
//
// Shapes are composited with standard src-over.  All strokes here are fully
// opaque, so src-over reduces to "later shape replaces earlier", but the
// composite is written generally so translucent strokes would still work.
//
// ICO format used here
// --------------------
// ICONDIR:      uint16 reserved=0, uint16 type=1, uint16 count
// ICONDIRENTRY: uint8 width, uint8 height, uint8 colorCount=0, uint8 reserved=0,
//               uint16 planes=1, uint16 bitCount=32,
//               uint32 bytesInRes, uint32 imageOffset
//               (width/height byte 0 means 256px)
// Each entry payload is either:
//   * a BMP DIB (BITMAPINFOHEADER + XOR pixels + AND mask) — used for the
//     small sizes 16..64, the layout every Windows shell path understands; or
//   * a complete PNG file — used for 128 and 256 (resedit / @electron/packager
//     detect PNG payloads by the 8-byte PNG signature and pass them through).
// A DIB entry is 40 + 4*w*h (32bpp BGRA, bottom-up) + 4*ceil(w/32)*h mask bytes,
// which is what makes the .ico comfortably larger than the PNG-only variant.
//
// Usage: node desktop/scripts/make-icon.mjs [outputDir]

import { deflateSync } from 'node:zlib';
import { mkdirSync, writeFileSync, readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const SCRIPT_DIR = dirname(fileURLToPath(import.meta.url));
const VIEWBOX = 64; // design space is 64x64
const SS = 4; // supersampling factor per axis

// ---------------------------------------------------------------------------
// Design geometry (mirrors lens_harness/web/favicon.svg)
// ---------------------------------------------------------------------------

/** Parse '#rrggbb' into [r, g, b] in 0..255. */
function hex(color) {
  const n = parseInt(color.slice(1), 16);
  return [(n >> 16) & 0xff, (n >> 8) & 0xff, n & 0xff];
}

/** Squared distance from point (px,py) to segment (ax,ay)-(bx,by). */
function distToSegment(px, py, ax, ay, bx, by) {
  const vx = bx - ax;
  const vy = by - ay;
  const wx = px - ax;
  const wy = py - ay;
  const len2 = vx * vx + vy * vy;
  // t is the projection parameter clamped to [0,1] (round caps at both ends).
  const t = len2 === 0 ? 0 : Math.max(0, Math.min(1, (wx * vx + wy * vy) / len2));
  const dx = wx - t * vx;
  const dy = wy - t * vy;
  return dx * dx + dy * dy;
}

/** Is (px,py) inside the rounded rectangle [x0,y0]-[x1,y1] with corner radius r? */
function insideRoundedRect(px, py, x0, y0, x1, y1, r) {
  if (px < x0 || px > x1 || py < y0 || py > y1) return false;
  // Clamp to the inner (non-corner) rectangle and measure distance to it.
  const cx = Math.max(x0 + r, Math.min(x1 - r, px));
  const cy = Math.max(y0 + r, Math.min(y1 - r, py));
  const dx = px - cx;
  const dy = py - cy;
  return dx * dx + dy * dy <= r * r;
}

/**
 * Build the ordered list of opaque shapes.  A shape is a predicate `hit(ux,uy)`
 * in viewBox units plus a fill colour.  Order matches SVG paint order.
 */
function buildShapes() {
  const shapes = [];
  const add = (rgb, hit) => shapes.push({ rgb, hit });

  // 1) Rounded-square background: <rect width=64 height=64 rx=10 fill=#0a0d14>
  add(hex('#0a0d14'), (x, y) => insideRoundedRect(x, y, 0, 0, 64, 64, 10));

  // Helper: a round-capped, round-joined stroke of half-width hw.
  const addSegment = (color, ax, ay, bx, by, width) => {
    const hw = width / 2;
    const hw2 = hw * hw;
    add(hex(color), (x, y) => distToSegment(x, y, ax, ay, bx, by) <= hw2);
  };

  // 2) White horizontal input line: (8,32)->(24,32), width 3.
  addSegment('#e9edf3', 8, 32, 24, 32, 3);

  // 3) Triangle outline (24,23)-(40,32)-(24,41) closed, width 2.5.
  //    Round joins/caps are the union of the three round-capped segments.
  addSegment('#e9edf3', 24, 23, 40, 32, 2.5);
  addSegment('#e9edf3', 40, 32, 24, 41, 2.5);
  addSegment('#e9edf3', 24, 41, 24, 23, 2.5);

  // 4) Three coloured output lines from (40,32), width 2.5.
  addSegment('#5ab9fc', 40, 32, 56, 18, 2.5);
  addSegment('#93c5fd', 40, 32, 56, 32, 2.5);
  addSegment('#f59e0b', 40, 32, 56, 46, 2.5);

  return shapes;
}

const SHAPES = buildShapes();

// ---------------------------------------------------------------------------
// Rasterizer
// ---------------------------------------------------------------------------

/**
 * Render the icon at `size`x`size` pixels as straight-alpha RGBA (Buffer).
 * Renders at 4x supersampling and box-downsamples premultiplied colour.
 */
function rasterize(size) {
  const big = size * SS; // supersampled width/height
  const unit = VIEWBOX / big; // viewBox units per supersample pixel
  const out = Buffer.alloc(size * size * 4);
  const n = SS * SS;

  for (let py = 0; py < size; py++) {
    for (let px = 0; px < size; px++) {
      // Premultiplied accumulators over the SSxSS block.
      let sumR = 0;
      let sumG = 0;
      let sumB = 0;
      let sumA = 0;

      for (let sy = 0; sy < SS; sy++) {
        for (let sx = 0; sx < SS; sx++) {
          // Sample at the centre of the supersample pixel.
          const ux = (px * SS + sx + 0.5) * unit;
          const uy = (py * SS + sy + 0.5) * unit;

          // Start transparent; composite each shape src-over.
          let r = 0;
          let g = 0;
          let b = 0;
          let a = 0;

          for (let i = 0; i < SHAPES.length; i++) {
            const shape = SHAPES[i];
            if (!shape.hit(ux, uy)) continue;
            // Source is opaque: sr=colour, sa=1.
            const sa = 1;
            const outA = sa + a * (1 - sa);
            // General src-over: (src*sa + dst*da*(1-sa)) / outA.
            r = (shape.rgb[0] / 255) * sa + r * a * (1 - sa);
            g = (shape.rgb[1] / 255) * sa + g * a * (1 - sa);
            b = (shape.rgb[2] / 255) * sa + b * a * (1 - sa);
            if (outA > 0) {
              r /= outA;
              g /= outA;
              b /= outA;
            }
            a = outA;
          }

          // Accumulate premultiplied colour and alpha.
          sumR += r * a;
          sumG += g * a;
          sumB += b * a;
          sumA += a;
        }
      }

      const meanA = sumA / n;
      const idx = (py * size + px) * 4;
      if (meanA > 0) {
        // Un-premultiply back to straight alpha, then quantise to 8 bits.
        out[idx] = Math.round((255 * (sumR / n)) / meanA);
        out[idx + 1] = Math.round((255 * (sumG / n)) / meanA);
        out[idx + 2] = Math.round((255 * (sumB / n)) / meanA);
      }
      out[idx + 3] = Math.round(255 * meanA);
    }
  }

  return out;
}

// ---------------------------------------------------------------------------
// PNG encoder (RGBA8, filter type 0, single IDAT)
// ---------------------------------------------------------------------------

const CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) {
      c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    }
    table[n] = c >>> 0;
  }
  return table;
})();

/** CRC-32 as required by PNG chunks. */
function crc32(buf) {
  let c = 0xffffffff;
  for (let i = 0; i < buf.length; i++) {
    c = CRC_TABLE[(c ^ buf[i]) & 0xff] ^ (c >>> 8);
  }
  return (c ^ 0xffffffff) >>> 0;
}

/** One PNG chunk: length(4) + type(4) + data + crc(4). */
function pngChunk(type, data) {
  const len = Buffer.alloc(4);
  len.writeUInt32BE(data.length, 0);
  const typeAndData = Buffer.concat([Buffer.from(type, 'ascii'), data]);
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(typeAndData), 0);
  return Buffer.concat([len, typeAndData, crc]);
}

const PNG_SIGNATURE = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);

/** Encode straight-alpha RGBA bytes as a PNG file (Buffer). */
function encodePng(width, height, rgba) {
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(width, 0);
  ihdr.writeUInt32BE(height, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 6; // colour type: RGBA
  ihdr[10] = 0; // compression: deflate
  ihdr[11] = 0; // filter method: adaptive
  ihdr[12] = 0; // interlace: none

  // Scanlines: one filter byte (0 = None) followed by width*4 bytes.
  const stride = width * 4;
  const raw = Buffer.alloc((stride + 1) * height);
  for (let y = 0; y < height; y++) {
    raw[y * (stride + 1)] = 0;
    rgba.copy(raw, y * (stride + 1) + 1, y * stride, (y + 1) * stride);
  }

  const idat = deflateSync(raw, { level: 9 });
  return Buffer.concat([
    PNG_SIGNATURE,
    pngChunk('IHDR', ihdr),
    pngChunk('IDAT', idat),
    pngChunk('IEND', Buffer.alloc(0)),
  ]);
}

// ---------------------------------------------------------------------------
// BMP/DIB icon payload (for the small ICO sizes)
// ---------------------------------------------------------------------------

/** Bytes per row of the 1-bit AND mask (rows padded to a 32-bit boundary). */
function maskRowBytes(size) {
  return Math.ceil(size / 32) * 4;
}

/**
 * Encode straight-alpha RGBA as a Windows icon DIB:
 * BITMAPINFOHEADER (40 bytes) + XOR bitmap (32bpp BGRA, bottom-up) + AND mask
 * (1bpp, bottom-up, bit=1 where the pixel is fully transparent).
 */
function encodeDibIcon(size, rgba) {
  const xorSize = size * size * 4;
  const maskSize = maskRowBytes(size) * size;
  const dib = Buffer.alloc(40 + xorSize + maskSize);

  // BITMAPINFOHEADER
  dib.writeUInt32LE(40, 0); // biSize
  dib.writeInt32LE(size, 4); // biWidth
  dib.writeInt32LE(size * 2, 8); // biHeight = XOR rows + AND-mask rows
  dib.writeUInt16LE(1, 12); // biPlanes
  dib.writeUInt16LE(32, 14); // biBitCount
  dib.writeUInt32LE(0, 16); // biCompression = BI_RGB
  dib.writeUInt32LE(xorSize + maskSize, 20); // biSizeImage
  // biXPelsPerMeter, biYPelsPerMeter, biClrUsed, biClrImportant stay 0.

  // XOR bitmap: bottom-up rows, B G R A byte order.
  for (let y = 0; y < size; y++) {
    const srcRow = size - 1 - y; // DIB rows are stored bottom-up
    for (let x = 0; x < size; x++) {
      const s = (srcRow * size + x) * 4;
      const d = 40 + (y * size + x) * 4;
      dib[d] = rgba[s + 2]; // blue
      dib[d + 1] = rgba[s + 1]; // green
      dib[d + 2] = rgba[s]; // red
      dib[d + 3] = rgba[s + 3]; // alpha
    }
  }

  // AND mask: bottom-up, bit 1 = fully transparent (alpha == 0).
  const maskBase = 40 + xorSize;
  const rowBytes = maskRowBytes(size);
  for (let y = 0; y < size; y++) {
    const srcRow = size - 1 - y;
    for (let x = 0; x < size; x++) {
      const a = rgba[(srcRow * size + x) * 4 + 3];
      if (a === 0) {
        dib[maskBase + y * rowBytes + (x >> 3)] |= 0x80 >> (x & 7);
      }
    }
  }

  return dib;
}

// ---------------------------------------------------------------------------
// ICO container (DIB for small sizes, PNG for 128/256)
// ---------------------------------------------------------------------------

/**
 * Build an .ico Buffer from [{ size, format: 'dib'|'png', data }] entries.
 * `data` is the raw payload (DIB or PNG file bytes).
 */
function buildIco(images) {
  const header = Buffer.alloc(6);
  header.writeUInt16LE(0, 0); // reserved
  header.writeUInt16LE(1, 2); // type: 1 = icon
  header.writeUInt16LE(images.length, 4);

  const dir = Buffer.alloc(16 * images.length);
  let offset = 6 + 16 * images.length; // payloads start right after the directory
  images.forEach((img, i) => {
    const o = i * 16;
    // 256 is encoded as 0 in the single-byte width/height fields.
    dir[o] = img.size >= 256 ? 0 : img.size;
    dir[o + 1] = img.size >= 256 ? 0 : img.size;
    dir[o + 2] = 0; // colour count (0 = true colour)
    dir[o + 3] = 0; // reserved
    dir.writeUInt16LE(1, o + 4); // planes
    dir.writeUInt16LE(32, o + 6); // bits per pixel
    dir.writeUInt32LE(img.data.length, o + 8); // bytesInRes
    dir.writeUInt32LE(offset, o + 12); // imageOffset
    offset += img.data.length;
  });

  return Buffer.concat([header, dir, ...images.map((img) => img.data)]);
}

// ---------------------------------------------------------------------------
// Self-verification: parse the written ICO back and check the directory.
// ---------------------------------------------------------------------------

/**
 * Parse an ICO buffer and assert structural consistency.
 * Returns [{ size, bytes, offset, format }].
 */
function verifyIco(buf) {
  const problems = [];
  if (buf.length < 6) throw new Error('ICO too small for ICONDIR');
  const reserved = buf.readUInt16LE(0);
  const type = buf.readUInt16LE(2);
  const count = buf.readUInt16LE(4);
  if (reserved !== 0) problems.push(`reserved=${reserved}, expected 0`);
  if (type !== 1) problems.push(`type=${type}, expected 1 (icon)`);
  if (count < 1) problems.push(`count=${count}, expected >= 1`);

  const dirEnd = 6 + 16 * count;
  if (dirEnd > buf.length) problems.push('directory extends past end of file');

  const entries = [];
  for (let i = 0; i < count; i++) {
    const o = 6 + i * 16;
    if (o + 16 > buf.length) {
      problems.push(`entry ${i} header past end of file`);
      break;
    }
    const w = buf[o];
    const h = buf[o + 1];
    const size = w === 0 ? 256 : w;
    const bytes = buf.readUInt32LE(o + 8);
    const offset = buf.readUInt32LE(o + 12);
    const planes = buf.readUInt16LE(o + 4);
    const bitCount = buf.readUInt16LE(o + 6);

    if (h !== w) problems.push(`entry ${i}: width byte ${w} != height byte ${h}`);
    if (planes !== 1) problems.push(`entry ${i}: planes=${planes}, expected 1`);
    if (bitCount !== 32) problems.push(`entry ${i}: bitCount=${bitCount}, expected 32`);
    if (offset < dirEnd) problems.push(`entry ${i}: offset ${offset} overlaps directory`);
    if (offset + bytes > buf.length) {
      problems.push(`entry ${i}: payload [${offset}, ${offset + bytes}) past EOF (${buf.length})`);
    }
    if (bytes < 8) problems.push(`entry ${i}: payload only ${bytes} bytes`);

    let format = 'unknown';
    const payload = buf.subarray(offset, offset + bytes);
    if (bytes >= 8 && payload.subarray(0, 8).equals(PNG_SIGNATURE)) {
      // PNG entry: IHDR must describe a `size`x`size` RGBA image.
      format = 'png';
      const pw = payload.readUInt32BE(16);
      const ph = payload.readUInt32BE(20);
      if (pw !== size || ph !== size) {
        problems.push(`entry ${i}: PNG is ${pw}x${ph}, directory says ${size}x${size}`);
      }
      if (payload[24] !== 8 || payload[25] !== 6) {
        problems.push(`entry ${i}: PNG is not 8-bit RGBA (depth=${payload[24]}, type=${payload[25]})`);
      }
    } else if (bytes >= 40 && payload.readUInt32LE(0) === 40) {
      // DIB entry: validate the BITMAPINFOHEADER and the computed payload size.
      format = 'dib';
      const biWidth = payload.readInt32LE(4);
      const biHeight = payload.readInt32LE(8);
      const biPlanes = payload.readUInt16LE(12);
      const biBitCount = payload.readUInt16LE(14);
      const biCompression = payload.readUInt32LE(16);
      const expected = 40 + size * size * 4 + maskRowBytes(size) * size;
      if (biWidth !== size) problems.push(`entry ${i}: DIB width=${biWidth}, expected ${size}`);
      if (biHeight !== size * 2) problems.push(`entry ${i}: DIB height=${biHeight}, expected ${size * 2}`);
      if (biPlanes !== 1) problems.push(`entry ${i}: DIB planes=${biPlanes}, expected 1`);
      if (biBitCount !== 32) problems.push(`entry ${i}: DIB bitCount=${biBitCount}, expected 32`);
      if (biCompression !== 0) problems.push(`entry ${i}: DIB compression=${biCompression}, expected 0`);
      if (bytes !== expected) problems.push(`entry ${i}: DIB size=${bytes}, expected ${expected}`);
    } else {
      problems.push(`entry ${i}: payload is neither PNG nor a 40-byte DIB header`);
    }
    entries.push({ size, bytes, offset, format });
  }

  if (problems.length > 0) {
    throw new Error('ICO verification failed:\n  ' + problems.join('\n  '));
  }
  return entries;
}

// ---------------------------------------------------------------------------
// Main
// ---------------------------------------------------------------------------

function main() {
  // Optional output directory argument; default: desktop/build (sibling of scripts/).
  const outDir = process.argv[2]
    ? resolve(process.argv[2])
    : join(SCRIPT_DIR, '..', 'build');
  mkdirSync(outDir, { recursive: true });

  const sizes = [16, 24, 32, 48, 64, 128, 256];

  // Render every size once.  Small sizes become DIB entries (classic shell
  // compatibility), large sizes become PNG entries (small, modern).
  const images = sizes.map((size) => {
    const rgba = rasterize(size);
    if (size <= 64) {
      return { size, format: 'dib', data: encodeDibIcon(size, rgba) };
    }
    return { size, format: 'png', data: encodePng(size, size, rgba) };
  });

  // The 256px PNG doubles as the standalone icon.png.
  const iconPng = images.find((img) => img.size === 256).data;
  const iconIco = buildIco(images);

  const pngPath = join(outDir, 'icon.png');
  const icoPath = join(outDir, 'icon.ico');
  writeFileSync(pngPath, iconPng);
  writeFileSync(icoPath, iconIco);

  // Read both files back and verify structure before reporting success.
  const pngBack = readFileSync(pngPath);
  if (!pngBack.subarray(0, 8).equals(PNG_SIGNATURE)) {
    throw new Error('icon.png does not start with the PNG signature');
  }
  const icoBack = readFileSync(icoPath);
  const entries = verifyIco(icoBack);

  console.log(`icon.png  ${pngBack.length} bytes  (256x256 RGBA)`);
  console.log(`icon.ico  ${icoBack.length} bytes  (${entries.length} entries)`);
  console.log('ICO verification: OK');
  for (const e of entries) {
    console.log(
      `  ${String(e.size).padStart(3)}px  ${String(e.bytes).padStart(6)} bytes  ` +
        `@ offset ${e.offset}  format=${e.format}`,
    );
  }
  console.log(`Wrote: ${pngPath}`);
  console.log(`Wrote: ${icoPath}`);
}

main();
