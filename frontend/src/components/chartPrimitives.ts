/**
 * Lightweight Charts v5 ISeriesPrimitive canvas renderers (QuantPulse V2.6).
 *
 * Single Responsibility (`AGENT-013`):
 * - RsiBandShadePrimitive: neutral band fill, dashed upper/lower lines, and OB/OS area tints.
 * - RsiDivergencePrimitive: crisp 2px divergence trendlines + clamped rounded pill badges.
 * - PriceDivergencePrimitive: optional mirrored divergence trendlines on the price pane.
 *
 * Renders strictly in media coordinate space via fancy-canvas so pan/zoom/resize/crosshair
 * stay pixel-locked with zero DOM drift.
 */

import type { CanvasRenderingTarget2D } from "fancy-canvas";
import type {
  IPrimitivePaneRenderer,
  IPrimitivePaneView,
  ISeriesPrimitive,
  PrimitivePaneViewZOrder,
  SeriesAttachedParameter,
  Time,
  UTCTimestamp,
} from "lightweight-charts";

import type {
  ChartCandlePoint,
  ChartDrawingRecord,
  ChartRsiDivergenceEvent,
} from "../types/api";
import { computeMeasureLabel, computeRrReadout } from "./chartDrawingsModel";

export interface RsiSeriesPoint {
  time: number;
  value: number;
}

export interface RsiBandShadeOptions {
  visible: boolean;
  showBands: boolean;
  showShading: boolean;
  upperBand: number;
  lowerBand: number;
  points: RsiSeriesPoint[];
}

export interface DivergencePrimitiveOptions {
  visible: boolean;
  showHidden: boolean;
  bullColor: string;
  bearColor: string;
  bullLineWidth: 1 | 2 | 3;
  bearLineWidth: 1 | 2 | 3;
  events: ChartRsiDivergenceEvent[];
}

type AttachedCtx = SeriesAttachedParameter<Time>;

function drawRoundedRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number,
): void {
  const rad = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(x + rad, y);
  ctx.lineTo(x + w - rad, y);
  ctx.quadraticCurveTo(x + w, y, x + w, y + rad);
  ctx.lineTo(x + w, y + h - rad);
  ctx.quadraticCurveTo(x + w, y + h, x + w - rad, y + h);
  ctx.lineTo(x + rad, y + h);
  ctx.quadraticCurveTo(x, y + h, x, y + h - rad);
  ctx.lineTo(x, y + rad);
  ctx.quadraticCurveTo(x, y, x + rad, y);
  ctx.closePath();
}

function buildRsiCurvePath(
  ctx: CanvasRenderingContext2D,
  coords: Array<{ x: number; y: number }>,
  baselineY: number,
): void {
  if (coords.length < 2) return;
  ctx.beginPath();
  ctx.moveTo(coords[0].x, baselineY);
  for (const pt of coords) {
    ctx.lineTo(pt.x, pt.y);
  }
  ctx.lineTo(coords[coords.length - 1].x, baselineY);
  ctx.closePath();
}

export class RsiBandShadePrimitive implements ISeriesPrimitive<Time> {
  private _attached: AttachedCtx | null = null;
  private _opts: RsiBandShadeOptions = {
    visible: true,
    showBands: true,
    showShading: true,
    upperBand: 60,
    lowerBand: 40,
    points: [],
  };
  private readonly _paneViews: readonly IPrimitivePaneView[];

  constructor() {
    const view: IPrimitivePaneView = {
      zOrder: (): PrimitivePaneViewZOrder => "bottom",
      renderer: (): IPrimitivePaneRenderer => ({
        draw: () => {
          // Drawn in drawBackground so the RSI line and divergence pills sit crisp on top.
        },
        drawBackground: (target: CanvasRenderingTarget2D) => this._drawBackground(target),
      }),
    };
    this._paneViews = [view];
  }

  attached(param: AttachedCtx): void {
    this._attached = param;
  }

  detached(): void {
    this._attached = null;
  }

  setOptions(opts: RsiBandShadeOptions): void {
    this._opts = opts;
    this._attached?.requestUpdate();
  }

  paneViews(): readonly IPrimitivePaneView[] {
    return this._paneViews;
  }

  private _drawBackground(target: CanvasRenderingTarget2D): void {
    const attached = this._attached;
    const opts = this._opts;
    if (!attached || !opts.visible) return;
    const upperY = attached.series.priceToCoordinate(opts.upperBand);
    const lowerY = attached.series.priceToCoordinate(opts.lowerBand);
    if (upperY === null || lowerY === null) return;

    const topY = Math.min(upperY, lowerY);
    const botY = Math.max(upperY, lowerY);

    target.useMediaCoordinateSpace(({ context: ctx, mediaSize }) => {
      const width = mediaSize.width;
      const height = mediaSize.height;
      if (width <= 0 || height <= 0) return;

      // 1) Neutral shaded RSI band (default 40-60) + dashed boundaries
      if (opts.showBands) {
        ctx.save();
        ctx.fillStyle = "rgba(139, 92, 246, 0.10)";
        ctx.fillRect(0, topY, width, Math.max(1, botY - topY));

        ctx.strokeStyle = "#64748B";
        ctx.lineWidth = 1;
        ctx.setLineDash([4, 4]);
        ctx.beginPath();
        ctx.moveTo(0, upperY);
        ctx.lineTo(width, upperY);
        ctx.moveTo(0, lowerY);
        ctx.lineTo(width, lowerY);
        ctx.stroke();
        ctx.restore();
      }

      // 2) Overbought (> upperBand) green tint & oversold (< lowerBand) red tint
      if (opts.showShading && opts.points.length >= 2) {
        const ts = attached.chart.timeScale();
        const coords: Array<{ x: number; y: number }> = [];
        for (const pt of opts.points) {
          const x = ts.timeToCoordinate(pt.time as UTCTimestamp);
          const y = attached.series.priceToCoordinate(pt.value);
          if (x !== null && y !== null) {
            coords.push({ x, y });
          }
        }
        if (coords.length >= 2) {
          // Overbought: above upperY (smaller Y in screen space)
          ctx.save();
          ctx.beginPath();
          ctx.rect(0, 0, width, Math.max(0, upperY));
          ctx.clip();
          buildRsiCurvePath(ctx, coords, upperY);
          ctx.fillStyle = "rgba(16, 185, 129, 0.22)";
          ctx.fill();
          ctx.restore();

          // Oversold: below lowerY (larger Y in screen space)
          ctx.save();
          ctx.beginPath();
          ctx.rect(0, lowerY, width, Math.max(0, height - lowerY));
          ctx.clip();
          buildRsiCurvePath(ctx, coords, lowerY);
          ctx.fillStyle = "rgba(239, 68, 68, 0.22)";
          ctx.fill();
          ctx.restore();
        }
      }
    });
  }
}

export class RsiDivergencePrimitive implements ISeriesPrimitive<Time> {
  private _attached: AttachedCtx | null = null;
  private _opts: DivergencePrimitiveOptions = {
    visible: true,
    showHidden: true,
    bullColor: "#22C55E",
    bearColor: "#EF4444",
    bullLineWidth: 2,
    bearLineWidth: 2,
    events: [],
  };
  private readonly _paneViews: readonly IPrimitivePaneView[];

  constructor() {
    const view: IPrimitivePaneView = {
      zOrder: (): PrimitivePaneViewZOrder => "top",
      renderer: (): IPrimitivePaneRenderer => ({
        draw: (target: CanvasRenderingTarget2D) => this._draw(target),
      }),
    };
    this._paneViews = [view];
  }

  attached(param: AttachedCtx): void {
    this._attached = param;
  }

  detached(): void {
    this._attached = null;
  }

  setOptions(opts: DivergencePrimitiveOptions): void {
    this._opts = opts;
    this._attached?.requestUpdate();
  }

  paneViews(): readonly IPrimitivePaneView[] {
    return this._paneViews;
  }

  private _draw(target: CanvasRenderingTarget2D): void {
    const attached = this._attached;
    const opts = this._opts;
    if (!attached || !opts.visible || opts.events.length === 0) return;

    const ts = attached.chart.timeScale();
    const series = attached.series;

    target.useMediaCoordinateSpace(({ context: ctx, mediaSize }) => {
      const width = mediaSize.width;
      const height = mediaSize.height;
      if (width <= 0 || height <= 0) return;

      ctx.save();
      ctx.font = 'bold 11px "Inter", system-ui, -apple-system, sans-serif';
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";

      const visibleEvents = opts.events
        .filter((ev) => {
          if (!opts.showHidden && (ev.div_type === "HID_BULL" || ev.div_type === "HID_BEAR")) {
            return false;
          }
          return ev.start_time < ev.end_time;
        })
        .slice(-16);

      for (const ev of visibleEvents) {
        const x1 = ts.timeToCoordinate(ev.start_time as UTCTimestamp);
        const y1 = series.priceToCoordinate(ev.start_rsi);
        const x2 = ts.timeToCoordinate(ev.end_time as UTCTimestamp);
        const y2 = series.priceToCoordinate(ev.end_rsi);
        if (x1 === null || y1 === null || x2 === null || y2 === null) continue;
        if (Math.max(x1, x2) < -24 || Math.min(x1, x2) > width + 24) continue;

        const isBull = ev.div_type === "REG_BULL" || ev.div_type === "HID_BULL";
        const isHidden = ev.div_type === "HID_BULL" || ev.div_type === "HID_BEAR";
        const color = isBull ? opts.bullColor : opts.bearColor;
        const label =
          ev.div_type === "REG_BULL"
            ? "Bull"
            : ev.div_type === "REG_BEAR"
              ? "Bear"
              : ev.div_type === "HID_BULL"
                ? "H-Bull"
                : "H-Bear";

        // Crisp divergence trendline
        ctx.save();
        ctx.strokeStyle = color;
        ctx.lineWidth = isBull ? opts.bullLineWidth : opts.bearLineWidth;
        ctx.lineCap = "round";
        ctx.setLineDash(isHidden ? [4, 3] : []);
        ctx.beginPath();
        ctx.moveTo(x1, y1);
        ctx.lineTo(x2, y2);
        ctx.stroke();
        ctx.restore();

        // Rounded pill badge anchored at second pivot, strictly clamped inside pane bounds
        const padX = 6;
        const pillH = 17;
        const textW = ctx.measureText(label).width;
        const pillW = Math.ceil(textW + padX * 2);
        const rawX = x2 - pillW / 2;
        const pillX = Math.max(4, Math.min(width - pillW - 4, rawX));
        const rawY = isBull ? y2 + 7 : y2 - pillH - 7;
        const pillY = Math.max(4, Math.min(height - pillH - 4, rawY));

        ctx.save();
        ctx.shadowColor = "rgba(0, 0, 0, 0.45)";
        ctx.shadowBlur = 4;
        ctx.shadowOffsetY = 1;
        drawRoundedRect(ctx, pillX, pillY, pillW, pillH, 4);
        if (isHidden) {
          ctx.fillStyle = "rgba(15, 23, 42, 0.90)";
          ctx.fill();
          ctx.shadowColor = "transparent";
          ctx.lineWidth = 1.25;
          ctx.strokeStyle = color;
          ctx.stroke();
        } else {
          ctx.fillStyle = color;
          ctx.fill();
        }
        ctx.restore();

        ctx.fillStyle = isHidden ? color : "#FFFFFF";
        ctx.fillText(label, pillX + pillW / 2, pillY + pillH / 2 + 0.5);
      }
      ctx.restore();
    });
  }
}

export class PriceDivergencePrimitive implements ISeriesPrimitive<Time> {
  private _attached: AttachedCtx | null = null;
  private _opts: DivergencePrimitiveOptions = {
    visible: false,
    showHidden: true,
    bullColor: "#22C55E",
    bearColor: "#EF4444",
    bullLineWidth: 2,
    bearLineWidth: 2,
    events: [],
  };
  private readonly _paneViews: readonly IPrimitivePaneView[];

  constructor() {
    const view: IPrimitivePaneView = {
      zOrder: (): PrimitivePaneViewZOrder => "normal",
      renderer: (): IPrimitivePaneRenderer => ({
        draw: (target: CanvasRenderingTarget2D) => this._draw(target),
      }),
    };
    this._paneViews = [view];
  }

  attached(param: AttachedCtx): void {
    this._attached = param;
  }

  detached(): void {
    this._attached = null;
  }

  setOptions(opts: DivergencePrimitiveOptions): void {
    this._opts = opts;
    this._attached?.requestUpdate();
  }

  paneViews(): readonly IPrimitivePaneView[] {
    return this._paneViews;
  }

  private _draw(target: CanvasRenderingTarget2D): void {
    const attached = this._attached;
    const opts = this._opts;
    if (!attached || !opts.visible || opts.events.length === 0) return;

    const ts = attached.chart.timeScale();
    const series = attached.series;

    target.useMediaCoordinateSpace(({ context: ctx, mediaSize }) => {
      const width = mediaSize.width;
      if (width <= 0) return;

      const visibleEvents = opts.events
        .filter((ev) => {
          if (!opts.showHidden && (ev.div_type === "HID_BULL" || ev.div_type === "HID_BEAR")) {
            return false;
          }
          return ev.start_time < ev.end_time;
        })
        .slice(-16);

      for (const ev of visibleEvents) {
        const x1 = ts.timeToCoordinate(ev.start_time as UTCTimestamp);
        const y1 = series.priceToCoordinate(ev.start_price);
        const x2 = ts.timeToCoordinate(ev.end_time as UTCTimestamp);
        const y2 = series.priceToCoordinate(ev.end_price);
        if (x1 === null || y1 === null || x2 === null || y2 === null) continue;
        if (Math.max(x1, x2) < -24 || Math.min(x1, x2) > width + 24) continue;

        const isBull = ev.div_type === "REG_BULL" || ev.div_type === "HID_BULL";
        const isHidden = ev.div_type === "HID_BULL" || ev.div_type === "HID_BEAR";

        ctx.save();
        ctx.strokeStyle = isBull ? opts.bullColor : opts.bearColor;
        ctx.lineWidth = isBull ? opts.bullLineWidth : opts.bearLineWidth;
        ctx.lineCap = "round";
        ctx.globalAlpha = 0.85;
        ctx.setLineDash(isHidden ? [4, 3] : []);
        ctx.beginPath();
        ctx.moveTo(x1, y1);
        ctx.lineTo(x2, y2);
        ctx.stroke();
        ctx.restore();
      }
    });
  }
}

// =========================================================================
// Cross-Timeframe Drawing Overlay Primitive (Lightweight Charts v5)
// =========================================================================

export const FIB_LEVELS: readonly number[] = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1];
const FIB_FILL_COLORS: readonly string[] = [
  "rgba(59, 130, 246, 0.08)",
  "rgba(16, 185, 129, 0.08)",
  "rgba(245, 158, 11, 0.09)",
  "rgba(139, 92, 246, 0.09)",
  "rgba(236, 72, 153, 0.08)",
  "rgba(100, 116, 139, 0.07)",
];

export interface DrawingOverlayOptions {
  visible: boolean;
  drawings: ChartDrawingRecord[];
  draft: ChartDrawingRecord | null;
  selectedId: string | null;
  candles: readonly ChartCandlePoint[];
}

function resolveTimeX(
  ts: ReturnType<AttachedCtx["chart"]["timeScale"]>,
  candles: readonly ChartCandlePoint[],
  targetTime: number,
): number | null {
  const direct = ts.timeToCoordinate(targetTime as UTCTimestamp);
  if (direct !== null) return direct;
  if (candles.length === 0) return null;
  // Cross-TF fallback: snap to containing/nearest bar on this timeframe
  let bestTime = candles[0].time;
  for (let i = 0; i < candles.length; i += 1) {
    const c = candles[i];
    if (c.time <= targetTime) {
      bestTime = c.time;
    } else {
      break;
    }
  }
  return ts.timeToCoordinate(bestTime as UTCTimestamp);
}

function countBarsBetween(
  candles: readonly ChartCandlePoint[],
  t1: number,
  t2: number,
): number {
  if (candles.length === 0) return 1;
  const lo = Math.min(t1, t2);
  const hi = Math.max(t1, t2);
  let count = 0;
  for (const c of candles) {
    if (c.time >= lo && c.time <= hi) count += 1;
  }
  return Math.max(1, count);
}

function drawAnchorHandle(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
): void {
  ctx.save();
  ctx.beginPath();
  ctx.arc(x, y, 5.5, 0, Math.PI * 2);
  ctx.fillStyle = "#FFFFFF";
  ctx.fill();
  ctx.lineWidth = 2;
  ctx.strokeStyle = "#2962ff";
  ctx.stroke();
  ctx.restore();
}

function distToSegment(
  px: number,
  py: number,
  x1: number,
  y1: number,
  x2: number,
  y2: number,
): number {
  const dx = x2 - x1;
  const dy = y2 - y1;
  const lenSq = dx * dx + dy * dy;
  if (lenSq < 1e-6) return Math.hypot(px - x1, py - y1);
  const t = Math.max(0, Math.min(1, ((px - x1) * dx + (py - y1) * dy) / lenSq));
  return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy));
}

export class DrawingOverlayPrimitive implements ISeriesPrimitive<Time> {
  private _attached: AttachedCtx | null = null;
  private _opts: DrawingOverlayOptions = {
    visible: true,
    drawings: [],
    draft: null,
    selectedId: null,
    candles: [],
  };
  private readonly _paneViews: readonly IPrimitivePaneView[];

  constructor() {
    const view: IPrimitivePaneView = {
      zOrder: (): PrimitivePaneViewZOrder => "top",
      renderer: (): IPrimitivePaneRenderer => ({
        draw: (target: CanvasRenderingTarget2D) => this._draw(target),
      }),
    };
    this._paneViews = [view];
  }

  attached(param: AttachedCtx): void {
    this._attached = param;
  }

  detached(): void {
    this._attached = null;
  }

  setOptions(opts: DrawingOverlayOptions): void {
    this._opts = opts;
    this._attached?.requestUpdate();
  }

  paneViews(): readonly IPrimitivePaneView[] {
    return this._paneViews;
  }

  getHandlesScreenCoords(drawing: ChartDrawingRecord): Array<{ handleIndex: number; x: number; y: number }> {
    const attached = this._attached;
    if (!attached) return [];
    const ts = attached.chart.timeScale();
    const series = attached.series;
    const out: Array<{ handleIndex: number; x: number; y: number }> = [];
    for (let i = 0; i < drawing.anchors.length; i += 1) {
      const a = drawing.anchors[i];
      const x = resolveTimeX(ts, this._opts.candles, a.time);
      const y = series.priceToCoordinate(a.price);
      if (x !== null && y !== null) out.push({ handleIndex: i, x, y });
    }
    // 3rd draggable handle for Long/Short R/R Target line
    const rr = computeRrReadout(drawing);
    if (rr && drawing.anchors.length >= 2) {
      const xEnd = resolveTimeX(ts, this._opts.candles, drawing.anchors[1].time);
      const yTgt = series.priceToCoordinate(rr.targetPrice);
      if (xEnd !== null && yTgt !== null) {
        out.push({ handleIndex: 2, x: xEnd, y: yTgt });
      }
    }
    return out;
  }

  hitTestDrawing(
    px: number,
    py: number,
    tolerance = 8,
  ): { id: string; handleIndex: number | null } | null {
    const attached = this._attached;
    if (!attached || !this._opts.visible) return null;
    const ts = attached.chart.timeScale();
    const series = attached.series;
    const candles = this._opts.candles;

    // 1. Check handles on selected drawing first
    if (this._opts.selectedId) {
      const sel = this._opts.drawings.find((d) => d.id === this._opts.selectedId);
      if (sel) {
        for (const h of this.getHandlesScreenCoords(sel)) {
          if (Math.hypot(px - h.x, py - h.y) <= tolerance + 3) {
            return { id: sel.id, handleIndex: h.handleIndex };
          }
        }
      }
    }

    // 2. Check drawing bodies in reverse order (topmost first)
    for (let i = this._opts.drawings.length - 1; i >= 0; i -= 1) {
      const d = this._opts.drawings[i];
      if (d.anchors.length === 0) continue;
      const x1 = resolveTimeX(ts, candles, d.anchors[0].time);
      const y1 = series.priceToCoordinate(d.anchors[0].price);
      if (y1 === null) continue;

      if (d.type === "hline") {
        if (Math.abs(py - y1) <= tolerance) return { id: d.id, handleIndex: null };
        continue;
      }
      if (x1 === null) continue;
      if (d.type === "text") {
        if (Math.abs(px - x1) <= 90 && Math.abs(py - y1) <= 18) {
          return { id: d.id, handleIndex: null };
        }
        continue;
      }
      if (d.anchors.length < 2) continue;
      const x2 = resolveTimeX(ts, candles, d.anchors[1].time);
      const y2 = series.priceToCoordinate(d.anchors[1].price);
      if (x2 === null || y2 === null) continue;

      if (d.type === "trendline" || d.type === "ray") {
        let rx2: number = x2;
        let ry2: number = y2;
        if (d.type === "ray" && Math.abs(x2 - x1) > 0.5) {
          const slope = (y2 - y1) / (x2 - x1);
          rx2 = x2 > x1 ? 4000 : -4000;
          ry2 = y1 + slope * (rx2 - x1);
        }
        if (distToSegment(px, py, x1, y1, rx2, ry2) <= tolerance) {
          return { id: d.id, handleIndex: null };
        }
      } else if (d.type === "rect" || d.type === "measure" || d.type === "fib") {
        const minX = Math.min(x1, x2) - tolerance;
        const maxX = Math.max(x1, x2) + tolerance;
        const minY = Math.min(y1, y2) - tolerance;
        const maxY = Math.max(y1, y2) + tolerance;
        if (px >= minX && px <= maxX && py >= minY && py <= maxY) {
          return { id: d.id, handleIndex: null };
        }
      } else if (d.type === "long_pos" || d.type === "short_pos") {
        const rr = computeRrReadout(d);
        if (!rr) continue;
        const yTgt = series.priceToCoordinate(rr.targetPrice);
        if (yTgt === null) continue;
        const minX = Math.min(x1, x2) - tolerance;
        const maxX = Math.max(x1, x2) + tolerance;
        const minY = Math.min(y1, y2, yTgt) - tolerance;
        const maxY = Math.max(y1, y2, yTgt) + tolerance;
        if (px >= minX && px <= maxX && py >= minY && py <= maxY) {
          return { id: d.id, handleIndex: null };
        }
      }
    }
    return null;
  }

  private _draw(target: CanvasRenderingTarget2D): void {
    const attached = this._attached;
    const opts = this._opts;
    if (!attached || !opts.visible) return;
    const list = opts.draft ? [...opts.drawings, opts.draft] : opts.drawings;
    if (list.length === 0) return;

    const ts = attached.chart.timeScale();
    const series = attached.series;

    target.useMediaCoordinateSpace(({ context: ctx, mediaSize }) => {
      const width = mediaSize.width;
      const height = mediaSize.height;
      if (width <= 0 || height <= 0) return;

      for (const d of list) {
        if (d.anchors.length === 0) continue;
        const isSelected = d.id === opts.selectedId;
        const color = d.color || "#2962ff";
        const lw = d.lineWidth ?? 2;
        const x1 = resolveTimeX(ts, opts.candles, d.anchors[0].time);
        const y1 = series.priceToCoordinate(d.anchors[0].price);
        if (y1 === null) continue;

        ctx.save();
        if (d.type === "hline") {
          ctx.strokeStyle = color;
          ctx.lineWidth = isSelected ? lw + 0.5 : lw;
          ctx.beginPath();
          ctx.moveTo(0, y1);
          ctx.lineTo(width, y1);
          ctx.stroke();

          // Right-axis price pill
          const pTxt = d.anchors[0].price.toFixed(2);
          ctx.font = 'bold 10px "JetBrains Mono", ui-monospace, monospace';
          const tw = Math.ceil(ctx.measureText(pTxt).width + 10);
          const ph = 16;
          drawRoundedRect(ctx, width - tw - 2, Math.max(2, y1 - ph / 2), tw, ph, 3);
          ctx.fillStyle = color;
          ctx.fill();
          ctx.fillStyle = "#FFFFFF";
          ctx.textAlign = "center";
          ctx.textBaseline = "middle";
          ctx.fillText(pTxt, width - tw / 2 - 2, y1 + 0.5);

          if (isSelected && x1 !== null) {
            drawAnchorHandle(ctx, Math.max(8, Math.min(width - 8, x1)), y1);
          }
          ctx.restore();
          continue;
        }

        if (x1 === null) {
          ctx.restore();
          continue;
        }

        if (d.type === "text") {
          const txt = d.text?.trim() || "Note";
          ctx.font = '600 12px "Inter", system-ui, sans-serif';
          const tw = Math.ceil(ctx.measureText(txt).width + 12);
          const th = 22;
          const bx = Math.max(4, Math.min(width - tw - 4, x1));
          const by = Math.max(4, Math.min(height - th - 4, y1 - th / 2));
          drawRoundedRect(ctx, bx, by, tw, th, 4);
          ctx.fillStyle = "rgba(15, 23, 42, 0.90)";
          ctx.fill();
          ctx.strokeStyle = isSelected ? "#2962ff" : color;
          ctx.lineWidth = isSelected ? 1.5 : 1;
          ctx.stroke();
          ctx.fillStyle = "#F8FAFC";
          ctx.textAlign = "left";
          ctx.textBaseline = "middle";
          ctx.fillText(txt, bx + 6, by + th / 2 + 0.5);
          if (isSelected) drawAnchorHandle(ctx, x1, y1);
          ctx.restore();
          continue;
        }

        if (d.anchors.length < 2) {
          drawAnchorHandle(ctx, x1, y1);
          ctx.restore();
          continue;
        }

        const x2 = resolveTimeX(ts, opts.candles, d.anchors[1].time);
        const y2 = series.priceToCoordinate(d.anchors[1].price);
        if (x2 === null || y2 === null) {
          ctx.restore();
          continue;
        }

        if (d.type === "trendline" || d.type === "ray") {
          ctx.strokeStyle = color;
          ctx.lineWidth = isSelected ? lw + 0.5 : lw;
          ctx.lineCap = "round";
          ctx.beginPath();
          ctx.moveTo(x1, y1);
          if (d.type === "ray" && Math.abs(x2 - x1) > 0.5) {
            const slope = (y2 - y1) / (x2 - x1);
            const endX = x2 > x1 ? width + 40 : -40;
            const endY = y1 + slope * (endX - x1);
            ctx.lineTo(endX, endY);
          } else {
            ctx.lineTo(x2, y2);
          }
          ctx.stroke();
        } else if (d.type === "rect") {
          const rx = Math.min(x1, x2);
          const ry = Math.min(y1, y2);
          const rw = Math.max(2, Math.abs(x2 - x1));
          const rh = Math.max(2, Math.abs(y2 - y1));
          ctx.fillStyle = "rgba(41, 98, 255, 0.14)";
          ctx.fillRect(rx, ry, rw, rh);
          ctx.strokeStyle = color;
          ctx.lineWidth = isSelected ? 1.8 : 1.2;
          ctx.strokeRect(rx, ry, rw, rh);
        } else if (d.type === "fib") {
          const left = Math.min(x1, x2);
          const right = Math.max(x1, x2);
          const wBox = Math.max(24, right - left);
          const pStart = d.anchors[0].price;
          const pEnd = d.anchors[1].price;
          const diff = pEnd - pStart;
          const ys: number[] = [];
          for (const lvl of FIB_LEVELS) {
            const pLvl = pEnd - diff * lvl;
            const py = series.priceToCoordinate(pLvl);
            ys.push(py ?? y1);
          }
          for (let k = 0; k < FIB_LEVELS.length - 1; k += 1) {
            const top = Math.min(ys[k], ys[k + 1]);
            const bandH = Math.abs(ys[k + 1] - ys[k]);
            ctx.fillStyle = FIB_FILL_COLORS[k % FIB_FILL_COLORS.length];
            ctx.fillRect(left, top, wBox, bandH);
          }
          ctx.font = '600 10px "JetBrains Mono", ui-monospace, monospace';
          ctx.textBaseline = "middle";
          for (let k = 0; k < FIB_LEVELS.length; k += 1) {
            const lvl = FIB_LEVELS[k];
            const pLvl = pEnd - diff * lvl;
            const py = ys[k];
            ctx.strokeStyle = k === 0 || k === 6 ? color : "rgba(148, 163, 184, 0.75)";
            ctx.lineWidth = k === 3 ? 1.4 : 1;
            ctx.setLineDash(k === 0 || k === 6 ? [] : [4, 3]);
            ctx.beginPath();
            ctx.moveTo(left, py);
            ctx.lineTo(left + wBox, py);
            ctx.stroke();
            ctx.setLineDash([]);
            ctx.fillStyle = "#E2E8F0";
            ctx.textAlign = "left";
            ctx.fillText(`${lvl} (${pLvl.toFixed(2)})`, left + 4, py - 7);
          }
        } else if (d.type === "measure") {
          const rx = Math.min(x1, x2);
          const ry = Math.min(y1, y2);
          const rw = Math.max(2, Math.abs(x2 - x1));
          const rh = Math.max(2, Math.abs(y2 - y1));
          const up = d.anchors[1].price >= d.anchors[0].price;
          const tint = up ? "rgba(16, 185, 129, 0.16)" : "rgba(239, 68, 68, 0.16)";
          const border = up ? "#10B981" : "#EF4444";
          ctx.fillStyle = tint;
          ctx.fillRect(rx, ry, rw, rh);
          ctx.strokeStyle = border;
          ctx.lineWidth = 1.2;
          ctx.setLineDash([4, 3]);
          ctx.strokeRect(rx, ry, rw, rh);
          ctx.setLineDash([]);

          const bars = d.barCount ?? countBarsBetween(opts.candles, d.anchors[0].time, d.anchors[1].time);
          const lbl = computeMeasureLabel(d.anchors[0].price, d.anchors[1].price, bars);
          ctx.font = 'bold 11px "JetBrains Mono", ui-monospace, monospace';
          const tw = Math.ceil(ctx.measureText(lbl).width + 14);
          const ph = 20;
          const px = Math.max(4, Math.min(width - tw - 4, rx + rw / 2 - tw / 2));
          const py = Math.max(4, ry - ph - 6);
          drawRoundedRect(ctx, px, py, tw, ph, 4);
          ctx.fillStyle = border;
          ctx.fill();
          ctx.fillStyle = "#FFFFFF";
          ctx.textAlign = "center";
          ctx.textBaseline = "middle";
          ctx.fillText(lbl, px + tw / 2, py + ph / 2 + 0.5);
        } else if (d.type === "long_pos" || d.type === "short_pos") {
          const rr = computeRrReadout(d);
          if (rr) {
            const yTgt = series.priceToCoordinate(rr.targetPrice);
            if (yTgt !== null) {
              const left = Math.min(x1, x2);
              const wBox = Math.max(42, Math.abs(x2 - x1));
              // Profit zone (green)
              const tTop = Math.min(y1, yTgt);
              const tH = Math.max(2, Math.abs(yTgt - y1));
              ctx.fillStyle = "rgba(16, 185, 129, 0.18)";
              ctx.fillRect(left, tTop, wBox, tH);
              ctx.strokeStyle = "#10B981";
              ctx.lineWidth = 1.2;
              ctx.strokeRect(left, tTop, wBox, tH);
              // Stop zone (red)
              const sTop = Math.min(y1, y2);
              const sH = Math.max(2, Math.abs(y2 - y1));
              ctx.fillStyle = "rgba(239, 68, 68, 0.18)";
              ctx.fillRect(left, sTop, wBox, sH);
              ctx.strokeStyle = "#EF4444";
              ctx.lineWidth = 1.2;
              ctx.strokeRect(left, sTop, wBox, sH);
              // Entry line
              ctx.strokeStyle = "#E2E8F0";
              ctx.lineWidth = 1.4;
              ctx.beginPath();
              ctx.moveTo(left, y1);
              ctx.lineTo(left + wBox, y1);
              ctx.stroke();

              // On-canvas R/R readout pill
              ctx.font = 'bold 10px "JetBrains Mono", ui-monospace, monospace';
              const tw = Math.ceil(ctx.measureText(rr.label).width + 12);
              const ph = 18;
              const bx = Math.max(4, Math.min(width - tw - 4, left));
              const by = Math.max(4, Math.min(tTop, sTop) - ph - 4);
              drawRoundedRect(ctx, bx, by, tw, ph, 4);
              ctx.fillStyle = "rgba(15, 23, 42, 0.94)";
              ctx.fill();
              ctx.strokeStyle = isSelected ? "#2962ff" : "#334155";
              ctx.lineWidth = 1;
              ctx.stroke();
              ctx.fillStyle = "#F8FAFC";
              ctx.textAlign = "left";
              ctx.textBaseline = "middle";
              ctx.fillText(rr.label, bx + 6, by + ph / 2 + 0.5);

              if (isSelected) {
                drawAnchorHandle(ctx, x2, yTgt);
              }
            }
          }
        }

        if (isSelected) {
          drawAnchorHandle(ctx, x1, y1);
          drawAnchorHandle(ctx, x2, y2);
        }
        ctx.restore();
      }
    });
  }
}
