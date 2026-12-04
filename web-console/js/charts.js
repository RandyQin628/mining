/**
 * Page 2 (`/analysis`) — HiDPI Native 4-Track Vertically Synchronized Engineering Chart Engine
 * Fixes:
 *   - ResizeObserver + window.devicePixelRatio 1:1 crisp subpixel rendering
 *   - Dedicated right gutter (`padR = 92`) for Track 3 threshold labels (zero collision with curves!)
 *   - Non-overlapping pill badge for blast veto markers inside Track 4
 */

export class SynchronizedFourTrackChart {
  constructor(canvasEl, readoutEl) {
    this.canvas = canvasEl;
    this.ctx = canvasEl.getContext('2d');
    this.readoutEl = readoutEl;
    this.cssW = 1040;
    this.cssH = 556;
    this.payload = null;
    this.hoverIdx = null;

    this._initResizeObserver();
    this._bindMouse();
  }

  _initResizeObserver() {
    const syncSize = () => {
      const wrap = this.canvas.parentElement;
      if (!wrap) return;
      const rect = wrap.getBoundingClientRect();
      if (rect.width < 40 || rect.height < 40) return;
      const dpr = Math.min(2.5, window.devicePixelRatio || 1);
      this.cssW = rect.width;
      this.cssH = rect.height;
      const targetW = Math.round(rect.width * dpr);
      const targetH = Math.round(rect.height * dpr);
      if (this.canvas.width !== targetW || this.canvas.height !== targetH) {
        this.canvas.width = targetW;
        this.canvas.height = targetH;
      }
      this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      this.render();
    };

    if (typeof ResizeObserver !== 'undefined' && this.canvas.parentElement) {
      this._ro = new ResizeObserver(() => syncSize());
      this._ro.observe(this.canvas.parentElement);
    }
    window.addEventListener('resize', syncSize);
    syncSize();
  }

  setData(apiData) {
    this.payload = apiData;
    this.hoverIdx = apiData?.series?.length ? apiData.series.length - 1 : null;
    this.render();
  }

  _bindMouse() {
    this.canvas.addEventListener('mousemove', (e) => {
      if (!this.payload?.series?.length) return;
      const rect = this.canvas.getBoundingClientRect();
      const sx = e.clientX - rect.left;
      const padL = 72;
      const padR = 92;
      const plotW = this.cssW - padL - padR;
      const n = this.payload.series.length;
      if (sx < padL || sx > padL + plotW) return;
      const ratio = (sx - padL) / Math.max(1, plotW);
      this.hoverIdx = Math.min(n - 1, Math.max(0, Math.round(ratio * Math.max(1, n - 1))));
      this.render();
    });
  }

  _isDarkMode() {
    const meta = document.getElementById('meta-color-scheme');
    return meta && meta.content === 'dark';
  }

  render() {
    const ctx = this.ctx;
    const w = this.cssW;
    const h = this.cssH;
    if (w < 40 || h < 40) return;
    const dark = this._isDarkMode();

    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = dark ? '#0f172a' : '#ffffff';
    ctx.fillRect(0, 0, w, h);

    const series = this.payload?.series || [];
    if (!series.length) {
      ctx.fillStyle = '#64748b';
      ctx.font = '13.5px "Microsoft YaHei UI", sans-serif';
      ctx.fillText('暂无该测点时序观测记录', w / 2 - 70, h / 2);
      return;
    }

    const padL = 72;
    const padR = 92; // Dedicated right gutter for threshold tags so curves NEVER collide with text!
    const plotW = Math.max(120, w - padL - padR);
    const tracks = [
      { title: '① 累积变形与 Hampel+AKF 滤波 (mm)', top: 20, height: 108 },
      { title: '② 平滑变形速率 v(t) (mm/d)', top: 154, height: 104 },
      { title: '③ 改进切线角 T(t) (°) 与降雨动态阈值', top: 284, height: 114 },
      { title: '④ 0.2mm雨强(蓝柱) / 微破裂频次(橙柱) / 爆破拦截灰带', top: 424, height: 104 },
    ];

    const gridColor = dark ? 'rgba(148, 163, 184, 0.14)' : '#e2e8f0';
    const axisText = dark ? '#94a3b8' : '#475569';
    const titleText = dark ? '#e2e8f0' : '#0f172a';

    const n = series.length;
    const xOf = (i) => (n === 1 ? padL + plotW / 2 : padL + (i / (n - 1)) * plotW);

    tracks.forEach((tr) => {
      ctx.strokeStyle = gridColor;
      ctx.lineWidth = 1;
      ctx.strokeRect(padL, tr.top, plotW, tr.height);
      for (let g = 1; g <= 3; g++) {
        const gy = tr.top + (tr.height * g) / 4;
        ctx.beginPath();
        ctx.moveTo(padL, gy);
        ctx.lineTo(padL + plotW, gy);
        ctx.stroke();
      }
      ctx.fillStyle = titleText;
      ctx.font = 'bold 11.5px "Microsoft YaHei UI", sans-serif';
      ctx.fillText(tr.title, padL + 4, tr.top - 5);
    });

    // Gateway-Vetoed Blast Vertical Gray Bands (with non-colliding pill badge inside Track 4!)
    const tMin = series[0].collect_epoch;
    const tMax = series[n - 1].collect_epoch;
    const blastEvents = this.payload?.blast_events || [];
    let lastLabelX = -999;
    blastEvents.forEach((be) => {
      if (be.event_epoch >= tMin - 600 && be.event_epoch <= tMax + 600) {
        let bestIdx = 0;
        let bestDist = Infinity;
        series.forEach((s, idx) => {
          const d = Math.abs(s.collect_epoch - be.event_epoch);
          if (d < bestDist) {
            bestDist = d;
            bestIdx = idx;
          }
        });
        const bx = xOf(bestIdx);
        tracks.forEach((tr) => {
          ctx.fillStyle = dark ? 'rgba(148, 163, 184, 0.18)' : 'rgba(100, 116, 139, 0.14)';
          ctx.fillRect(Math.max(padL, bx - 9), tr.top, 18, tr.height);
        });
        if (Math.abs(bx - lastLabelX) > 95) {
          lastLabelX = bx;
          const tagTxt = `爆破否决(-${be.step_stripped_mm.toFixed(2)}mm)`;
          ctx.font = 'bold 10px "Microsoft YaHei UI", sans-serif';
          const tw = ctx.measureText(tagTxt).width + 10;
          const tx = Math.min(padL + plotW - tw - 4, Math.max(padL + 6, bx - tw / 2));
          const ty = tracks[3].top + 10;
          ctx.fillStyle = dark ? 'rgba(13, 148, 136, 0.28)' : 'rgba(204, 251, 241, 0.92)';
          ctx.strokeStyle = '#0d9488';
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.roundRect(tx, ty, tw, 16, 4);
          ctx.fill();
          ctx.stroke();
          ctx.fillStyle = dark ? '#5eead4' : '#0f766e';
          ctx.fillText(tagTxt, tx + 5, ty + 11.5);
        }
      }
    });

    const makeY = (tr, val, minV, maxV) => {
      const span = Math.max(1e-6, maxV - minV);
      const clamped = Math.min(maxV, Math.max(minV, val));
      return tr.top + tr.height - ((clamped - minV) / span) * (tr.height - 14) - 6;
    };

    const drawYLabels = (tr, minV, maxV, unit = '') => {
      ctx.fillStyle = axisText;
      ctx.font = '10.5px Consolas, monospace';
      ctx.textAlign = 'right';
      ctx.fillText(`${maxV.toFixed(1)}${unit}`, padL - 6, tr.top + 11);
      ctx.fillText(`${((minV + maxV) / 2).toFixed(1)}${unit}`, padL - 6, tr.top + tr.height / 2 + 4);
      ctx.fillText(`${minV.toFixed(1)}${unit}`, padL - 6, tr.top + tr.height - 4);
      ctx.textAlign = 'left';
    };

    // ==================== Track 1: Displacement ====================
    const allDisp = series.flatMap((s) => [s.raw_disp_mm, s.akf_disp_mm]);
    const dMin = Math.min(...allDisp) - 1.0;
    const dMax = Math.max(dMin + 5.0, Math.max(...allDisp) * 1.05);
    drawYLabels(tracks[0], dMin, dMax);

    ctx.save();
    ctx.strokeStyle = dark ? 'rgba(148, 163, 184, 0.55)' : '#94a3b8';
    ctx.setLineDash([3, 3]);
    ctx.lineWidth = 1.2;
    ctx.beginPath();
    series.forEach((s, i) => {
      const x = xOf(i);
      const y = makeY(tracks[0], s.raw_disp_mm, dMin, dMax);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();
    ctx.restore();

    ctx.strokeStyle = '#0284c7';
    ctx.lineWidth = 2.1;
    ctx.beginPath();
    series.forEach((s, i) => {
      const x = xOf(i);
      const y = makeY(tracks[0], s.akf_disp_mm, dMin, dMax);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();

    series.forEach((s, i) => {
      if (s.outlier_rejected) {
        const x = xOf(i);
        const y = makeY(tracks[0], s.raw_disp_mm, dMin, dMax);
        ctx.strokeStyle = '#ef4444';
        ctx.lineWidth = 1.8;
        ctx.beginPath();
        ctx.moveTo(x - 4, y - 4);
        ctx.lineTo(x + 4, y + 4);
        ctx.moveTo(x + 4, y - 4);
        ctx.lineTo(x - 4, y + 4);
        ctx.stroke();
      }
    });

    // ==================== Track 2: Velocity ====================
    const vMax = Math.max(10.0, ...series.map((s) => s.velocity_mm_d)) * 1.08;
    drawYLabels(tracks[1], 0, vMax);
    ctx.strokeStyle = '#f97316';
    ctx.lineWidth = 2.0;
    ctx.beginPath();
    series.forEach((s, i) => {
      const x = xOf(i);
      const y = makeY(tracks[1], s.velocity_mm_d, 0, vMax);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();

    // ==================== Track 3: SKLGP Tangent Angle T(t) ====================
    drawYLabels(tracks[2], 0, 90, '°');
    const latestRain = series[n - 1]?.effective_rain_mm || 0;
    const latestRain1h = series[n - 1]?.rain_1h_mm || 0;
    const rainShifted = latestRain >= 50.0 || latestRain1h >= 15.0;

    // Ordered top-down (`85 -> 75 -> 65 -> 45`) with right-gutter anti-collision vertical spacing!
    const thLines = [
      { deg: 85, color: '#dc2626', label: '85°红' },
      { deg: rainShifted ? 75 : 80, color: '#ea580c', label: rainShifted ? '75°橙(雨移)' : '80°橙' },
      { deg: rainShifted ? 65 : 70, color: '#d97706', label: rainShifted ? '65°黄(雨移)' : '70°黄' },
      { deg: 45, color: '#3b82f6', label: '45°蓝' },
    ];
    ctx.save();
    ctx.setLineDash([5, 4]);
    ctx.lineWidth = 1.1;
    let prevLabelY = -999;
    thLines.forEach((th) => {
      const y = makeY(tracks[2], th.deg, 0, 90);
      ctx.strokeStyle = th.color;
      ctx.beginPath();
      ctx.moveTo(padL, y);
      ctx.lineTo(padL + plotW, y);
      ctx.stroke();

      // Place text cleanly in the dedicated right gutter (`padL + plotW + 6`), never overlapping curves!
      const labelY = Math.max(y + 3, prevLabelY + 13);
      prevLabelY = labelY;
      ctx.fillStyle = th.color;
      ctx.font = 'bold 10.5px "Microsoft YaHei UI", sans-serif';
      ctx.fillText(th.label, padL + plotW + 6, labelY);
    });
    ctx.restore();

    ctx.strokeStyle = '#dc2626';
    ctx.lineWidth = 2.1;
    ctx.beginPath();
    series.forEach((s, i) => {
      const x = xOf(i);
      const y = makeY(tracks[2], s.tangent_deg, 0, 90);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();

    // ==================== Track 4: Rainfall & Micro-Seismic Bars ====================
    const rMax = Math.max(25.0, ...series.map((s) => Math.max(s.rain_1h_mm, s.ms_event_cnt)));
    drawYLabels(tracks[3], 0, rMax);
    const barW = Math.max(3, Math.min(12, (plotW / Math.max(10, n)) * 0.36));

    series.forEach((s, i) => {
      const x = xOf(i);
      const baseBtm = tracks[3].top + tracks[3].height - 2;
      if (s.rain_1h_mm > 0) {
        const yTop = makeY(tracks[3], s.rain_1h_mm, 0, rMax);
        ctx.fillStyle = 'rgba(59, 130, 246, 0.78)';
        ctx.fillRect(x - barW - 1, yTop, barW, Math.max(2, baseBtm - yTop));
      }
      if (s.ms_event_cnt > 0) {
        const yTop = makeY(tracks[3], s.ms_event_cnt, 0, rMax);
        ctx.fillStyle = s.ms_event_cnt >= 10 ? 'rgba(220, 38, 38, 0.85)' : 'rgba(245, 158, 11, 0.80)';
        ctx.fillRect(x + 1, yTop, barW, Math.max(2, baseBtm - yTop));
      }
    });

    // Bottom X-Axis Timestamps
    ctx.fillStyle = axisText;
    ctx.font = '10.5px Consolas, monospace';
    const tickCount = Math.min(6, n);
    for (let k = 0; k < tickCount; k++) {
      const idx = Math.round((k / Math.max(1, tickCount - 1)) * (n - 1));
      const x = xOf(idx);
      const shortT = (series[idx].collect_time_bj || '').slice(5, 16);
      ctx.fillText(shortT, Math.min(padL + plotW - 68, Math.max(padL, x - 32)), h - 10);
    }

    // ==================== Synchronized Vertical Crosshair ====================
    if (this.hoverIdx !== null && series[this.hoverIdx]) {
      const hs = series[this.hoverIdx];
      const hx = xOf(this.hoverIdx);
      ctx.save();
      ctx.strokeStyle = dark ? '#38bdf8' : '#0f172a';
      ctx.setLineDash([4, 3]);
      ctx.lineWidth = 1.1;
      ctx.beginPath();
      ctx.moveTo(hx, tracks[0].top);
      ctx.lineTo(hx, tracks[3].top + tracks[3].height);
      ctx.stroke();
      ctx.restore();

      if (this.readoutEl) {
        const spikeNote = hs.outlier_rejected ? ' [Hampel野值剔除]' : '';
        const stepNote = hs.blast_step_mm > 0 ? ` [扣台阶${hs.blast_step_mm.toFixed(2)}mm]` : '';
        this.readoutEl.textContent =
          `时刻: ${hs.collect_time_bj} | 原始/滤波: ${hs.raw_disp_mm.toFixed(2)}/${hs.akf_disp_mm.toFixed(2)} mm${spikeNote}${stepNote} | ` +
          `速率: ${hs.velocity_mm_d.toFixed(2)} mm/d | T角: ${hs.tangent_deg.toFixed(1)}° | ` +
          `雨强: ${hs.rain_1h_mm.toFixed(1)}mm/h (Re=${hs.effective_rain_mm.toFixed(1)}) | 微破裂: ${hs.ms_event_cnt}次 | 等级: ${hs.alarm_level}`;
      }
    }
  }
}
