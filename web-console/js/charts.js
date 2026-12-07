/**
 * Page 2 (`/analysis`) — Dual-Mode Engineering Analysis Engine:
 *   1. `AllDevicesOverviewGrid` (`2x3` 6-Card Independent-Y-Axis Synchronized Overview Matrix)
 *   2. `SynchronizedFourTrackChart` (Single-Point 4-Track Deep Geotechnical Dive)
 */

import { formatAlarmLabel, formatSamplingTier } from './labels.js?v=2.6';

export class AllDevicesOverviewGrid {
  constructor(gridEl, onDrillDown) {
    this.gridEl = gridEl;
    this.onDrillDown = onDrillDown;
    this.devices = [];
    this.blastEvents = [];
    this.role = 'mine';
    this._cardNodes = new Map();

    if (typeof ResizeObserver !== 'undefined' && this.gridEl) {
      this._ro = new ResizeObserver(() => this.redrawAllCanvases());
      this._ro.observe(this.gridEl);
    }
    window.addEventListener('resize', () => this.redrawAllCanvases());
  }

  setData(apiAllData, role = 'mine') {
    this.devices = apiAllData?.devices || [];
    this.blastEvents = apiAllData?.blast_events || [];
    this.role = role;
    this._syncDomCards();
    this.redrawAllCanvases();
  }

  _isDarkMode() {
    const meta = document.getElementById('meta-color-scheme');
    return meta && meta.content === 'dark';
  }

  _syncDomCards() {
    if (!this.gridEl) return;

    // Build cards once cleanly so live ~20s WebSocket updates never tear down DOM or drop clicks!
    if (this._cardNodes.size !== this.devices.length) {
      this.gridEl.innerHTML = '';
      this._cardNodes.clear();
      for (const dev of this.devices) {
        const pid = dev.point_id;
        const card = document.createElement('article');
        card.className = 'ov-dev-card card-lvl-NORMAL';
        card.dataset.pid = pid;
        card.innerHTML = `
          <div class="ov-dev-head">
            <div class="minw-0">
              <div class="ov-dev-id">${pid} · ${dev.meta.point_name}</div>
              <div class="ov-dev-name">${dev.meta.desc}</div>
            </div>
            <span class="lvl-pill lvl-NORMAL" data-el="pill">正常平稳</span>
          </div>
          <div class="ov-dev-kpis" data-el="kpis"></div>
          <div class="ov-mini-canvas-wrap">
            <canvas class="ov-mini-canvas"></canvas>
          </div>
          <div class="ov-dev-foot">
            <span data-el="foot-note">--</span>
            <span class="ov-drill-link">四轨精析 →</span>
          </div>
        `;
        card.addEventListener('click', () => {
          if (this.onDrillDown) this.onDrillDown(pid);
        });
        this.gridEl.appendChild(card);
        this._cardNodes.set(pid, {
          card,
          pill: card.querySelector('[data-el="pill"]'),
          kpis: card.querySelector('[data-el="kpis"]'),
          footNote: card.querySelector('[data-el="foot-note"]'),
          canvas: card.querySelector('canvas'),
        });
      }
    }

    for (const dev of this.devices) {
      const refs = this._cardNodes.get(dev.point_id);
      if (!refs) continue;
      const mtype = dev.meta.monitor_type;
      const last = dev.latest || dev.series?.[dev.series.length - 1] || {};
      const lvl = last.alarm_level || 'NORMAL';

      refs.card.className = `ov-dev-card card-lvl-${lvl}`;
      refs.pill.className = `lvl-pill lvl-${lvl}`;
      refs.pill.textContent = formatAlarmLabel(lvl);

      if (mtype === 'RAINFALL') {
        refs.kpis.innerHTML = `
          <div class="ov-mini-kpi"><span>小时雨强</span><strong>${(last.rain_1h_mm || 0).toFixed(1)} mm/h</strong></div>
          <div class="ov-mini-kpi"><span>有效雨量 Re</span><strong>${(last.effective_rain_mm || 0).toFixed(1)} mm</strong></div>
          <div class="ov-mini-kpi"><span>采集挡位</span><strong>${formatSamplingTier(last.sampling_tier_s)}</strong></div>
        `;
      } else if (mtype === 'KARST_BRITTLE') {
        refs.kpis.innerHTML = `
          <div class="ov-mini-kpi"><span>裂隙张开</span><strong>${(last.akf_disp_mm || 0).toFixed(2)} mm</strong></div>
          <div class="ov-mini-kpi"><span>微破裂频次</span><strong>${last.ms_event_cnt || 0} 次/窗</strong></div>
          <div class="ov-mini-kpi"><span>突增倍数</span><strong>${(last.ms_surge_ratio || 0).toFixed(1)} ×</strong></div>
        `;
      } else {
        refs.kpis.innerHTML = `
          <div class="ov-mini-kpi"><span>滤波累积</span><strong>${(last.akf_disp_mm || 0).toFixed(2)} mm</strong></div>
          <div class="ov-mini-kpi"><span>变形速率</span><strong>${(last.velocity_mm_d || 0).toFixed(2)} mm/d</strong></div>
          <div class="ov-mini-kpi"><span>切线角 T</span><strong>${(last.tangent_deg || 0).toFixed(1)} °</strong></div>
        `;
      }

      if (this.role === 'expert' && last.expert_internal_1v_diag) {
        const d = last.expert_internal_1v_diag;
        refs.footNote.innerHTML =
          d.model === 'C2_KARST_MS_COUPLED'
            ? `<strong style="color:#7c3aed">[专家C2] 突增 ${d.ms_surge_ratio ?? '--'}× (基线${d.bg_ms_rate})</strong>`
            : `<strong style="color:#7c3aed">[专家1/v] 1/v=${d.inv_v_d_per_mm ?? '--'} | R²=${d.r2 ?? '--'}</strong>`;
      } else {
        const lastSeriesItem = dev.series?.[dev.series.length - 1];
        const tsStr = (last.collect_time_bj || lastSeriesItem?.collect_time_bj || '').slice(5, 19) || '--';
        refs.footNote.textContent = `最新: ${tsStr} · ${formatSamplingTier(last.sampling_tier_s)}`;
      }
    }
  }

  redrawAllCanvases() {
    if (!this.gridEl || this.gridEl.closest('[hidden]')) return;
    const dark = this._isDarkMode();

    for (const dev of this.devices) {
      const refs = this._cardNodes.get(dev.point_id);
      if (!refs) continue;
      const canvas = refs.canvas;
      const wrap = canvas.parentElement;
      const rect = wrap.getBoundingClientRect();
      if (rect.width < 20 || rect.height < 20) continue;

      const dpr = Math.min(2.5, window.devicePixelRatio || 1);
      const targetW = Math.round(rect.width * dpr);
      const targetH = Math.round(rect.height * dpr);
      if (canvas.width !== targetW || canvas.height !== targetH) {
        canvas.width = targetW;
        canvas.height = targetH;
      }
      const ctx = canvas.getContext('2d');
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

      this._drawMiniChart(ctx, rect.width, rect.height, dev, dark);
    }
  }

  _drawMiniChart(ctx, w, h, dev, dark) {
    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = dark ? '#0b111d' : '#f8fafc';
    ctx.fillRect(0, 0, w, h);

    const series = dev.series || [];
    const padL = 42;
    const padR = 34;
    const padT = 16;
    const padB = 18;
    const plotW = Math.max(40, w - padL - padR);
    const plotH = Math.max(30, h - padT - padB);

    ctx.strokeStyle = dark ? 'rgba(148, 163, 184, 0.14)' : '#e2e8f0';
    ctx.lineWidth = 1;
    ctx.strokeRect(padL, padT, plotW, plotH);
    ctx.beginPath();
    ctx.moveTo(padL, padT + plotH / 2);
    ctx.lineTo(padL + plotW, padT + plotH / 2);
    ctx.stroke();

    if (!series.length) return;
    const n = series.length;
    const xOf = (i) => (n === 1 ? padL + plotW / 2 : padL + (i / (n - 1)) * plotW);
    const mtype = dev.meta.monitor_type;
    const axisColor = dark ? '#94a3b8' : '#64748b';

    if (mtype === 'RAINFALL') {
      const rMax = Math.max(15.0, ...series.map((s) => s.rain_1h_mm)) * 1.12;
      const reMax = Math.max(30.0, ...series.map((s) => s.effective_rain_mm)) * 1.12;
      const barW = Math.max(2.5, Math.min(9, (plotW / Math.max(8, n)) * 0.58));

      series.forEach((s, i) => {
        const x = xOf(i);
        const bh = (Math.max(0, s.rain_1h_mm) / rMax) * (plotH - 6);
        ctx.fillStyle = 'rgba(59, 130, 246, 0.78)';
        ctx.fillRect(x - barW / 2, padT + plotH - bh, barW, Math.max(1.5, bh));
      });

      // Antecedent effective rainfall Re curve (right axis)
      ctx.strokeStyle = '#0d9488';
      ctx.lineWidth = 1.8;
      ctx.beginPath();
      series.forEach((s, i) => {
        const x = xOf(i);
        const y = padT + plotH - (Math.min(reMax, s.effective_rain_mm) / reMax) * (plotH - 8) - 2;
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.stroke();

      this._drawMiniAxesLabels(ctx, padL, padR, padT, plotW, plotH, 0, rMax, 'mm/h', `Re ${reMax.toFixed(0)}`, axisColor, '#0d9488');
    } else if (mtype === 'KARST_BRITTLE') {
      const dVals = series.map((s) => s.akf_disp_mm);
      const dMin = Math.min(...dVals) - 0.3;
      const dMax = Math.max(dMin + 1.5, Math.max(...dVals) + 0.4);
      const msMax = Math.max(12, ...series.map((s) => s.ms_event_cnt)) * 1.1;
      const barW = Math.max(2.5, Math.min(8, (plotW / Math.max(8, n)) * 0.50));

      // Micro-seismic count bars (amber / red)
      series.forEach((s, i) => {
        if (s.ms_event_cnt > 0) {
          const x = xOf(i);
          const bh = (s.ms_event_cnt / msMax) * (plotH - 6);
          ctx.fillStyle = s.ms_event_cnt >= 10 ? 'rgba(220, 38, 38, 0.78)' : 'rgba(245, 158, 11, 0.65)';
          ctx.fillRect(x - barW / 2, padT + plotH - bh, barW, Math.max(1.5, bh));
        }
      });

      // Crack micro-opening solid line
      ctx.strokeStyle = '#0284c7';
      ctx.lineWidth = 2.0;
      ctx.beginPath();
      series.forEach((s, i) => {
        const x = xOf(i);
        const y = padT + plotH - ((s.akf_disp_mm - dMin) / (dMax - dMin)) * (plotH - 8) - 3;
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.stroke();

      this._drawMiniAxesLabels(ctx, padL, padR, padT, plotW, plotH, dMin, dMax, 'mm', `${Math.round(msMax)}次`, axisColor, '#d97706');
    } else {
      // SOIL_CRACK & SOIL_GNSS: Independent-scale Displacement (Blue) + Tangent Angle T(t) 0..90° (Red/Orange)
      const dVals = series.map((s) => s.akf_disp_mm);
      const dMin = Math.min(...dVals) - 0.5;
      const dMax = Math.max(dMin + 3.0, Math.max(...dVals) * 1.04);

      // 85 deg Red threshold dashed line
      const y85 = padT + plotH - (85 / 90) * (plotH - 8) - 3;
      ctx.save();
      ctx.setLineDash([4, 3]);
      ctx.strokeStyle = 'rgba(220, 38, 38, 0.45)';
      ctx.beginPath();
      ctx.moveTo(padL, y85);
      ctx.lineTo(padL + plotW, y85);
      ctx.stroke();
      ctx.restore();

      // Displacement shaded area + curve (Left Y-axis)
      ctx.beginPath();
      series.forEach((s, i) => {
        const x = xOf(i);
        const y = padT + plotH - ((s.akf_disp_mm - dMin) / (dMax - dMin)) * (plotH - 8) - 3;
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.strokeStyle = '#0284c7';
      ctx.lineWidth = 2.0;
      ctx.stroke();

      // Tangent Angle T(t) curve (Right Y-axis 0..90°)
      ctx.beginPath();
      series.forEach((s, i) => {
        const x = xOf(i);
        const y = padT + plotH - (Math.min(90, Math.max(0, s.tangent_deg)) / 90) * (plotH - 8) - 3;
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.strokeStyle = '#ea580c';
      ctx.lineWidth = 1.65;
      ctx.stroke();

      // Hampel spike red '×' markers
      series.forEach((s, i) => {
        if (s.outlier_rejected) {
          const x = xOf(i);
          const y = padT + 8;
          ctx.strokeStyle = '#ef4444';
          ctx.lineWidth = 1.6;
          ctx.beginPath();
          ctx.moveTo(x - 3, y - 3);
          ctx.lineTo(x + 3, y + 3);
          ctx.moveTo(x + 3, y - 3);
          ctx.lineTo(x - 3, y + 3);
          ctx.stroke();
        }
      });

      this._drawMiniAxesLabels(ctx, padL, padR, padT, plotW, plotH, dMin, dMax, 'mm', '90°T', axisColor, '#ea580c');
    }

    // Start / End time labels at bottom
    ctx.fillStyle = axisColor;
    ctx.font = '9.5px Consolas, monospace';
    ctx.fillText((series[0].collect_time_bj || '').slice(11, 16), padL, h - 4);
    const tEnd = (series[n - 1].collect_time_bj || '').slice(11, 16);
    ctx.fillText(tEnd, padL + plotW - 28, h - 4);
  }

  _drawMiniAxesLabels(ctx, padL, _padR, padT, plotW, plotH, minL, maxL, unitL, topRightLbl, leftColor, rightColor) {
    ctx.font = '9.5px Consolas, monospace';
    ctx.fillStyle = leftColor;
    ctx.textAlign = 'right';
    ctx.fillText(maxL.toFixed(1), padL - 4, padT + 9);
    ctx.fillText(minL.toFixed(1), padL - 4, padT + plotH - 2);
    ctx.textAlign = 'left';
    ctx.fillStyle = '#0284c7';
    ctx.fillText(`蓝:${unitL}`, padL + 4, padT - 4);

    ctx.fillStyle = rightColor;
    ctx.fillText(topRightLbl, padL + plotW + 3, padT + 9);
    ctx.fillText('0', padL + plotW + 3, padT + plotH - 2);
  }
}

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
    const padR = 92;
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

    // Track 1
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

    // Track 2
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

    // Track 3
    drawYLabels(tracks[2], 0, 90, '°');
    const latestRain = series[n - 1]?.effective_rain_mm || 0;
    const latestRain1h = series[n - 1]?.rain_1h_mm || 0;
    const rainShifted = latestRain >= 50.0 || latestRain1h >= 15.0;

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

    // Track 4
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

    ctx.fillStyle = axisText;
    ctx.font = '10.5px Consolas, monospace';
    const tickCount = Math.min(6, n);
    for (let k = 0; k < tickCount; k++) {
      const idx = Math.round((k / Math.max(1, tickCount - 1)) * (n - 1));
      const x = xOf(idx);
      const shortT = (series[idx].collect_time_bj || '').slice(5, 16);
      ctx.fillText(shortT, Math.min(padL + plotW - 68, Math.max(padL, x - 32)), h - 10);
    }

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
          `雨强: ${hs.rain_1h_mm.toFixed(1)}mm/h (Re=${hs.effective_rain_mm.toFixed(1)}) | 微破裂: ${hs.ms_event_cnt}次 | 判定: ${formatAlarmLabel(hs.alarm_level)} (${formatSamplingTier(hs.sampling_tier_s)})`;
      }
    }
  }
}
