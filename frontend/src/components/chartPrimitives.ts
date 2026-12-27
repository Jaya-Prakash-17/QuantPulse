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

import type { ChartRsiDivergenceEvent } from "../types/api";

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
