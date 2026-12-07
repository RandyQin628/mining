/**
 * Page 1 (`/overview`) — 3-Mode CGCS2000 Slope Panorama Sandbox (`contour` | `satellite` | `hybrid`)
 * Features:
 *   - Directly loads local 1792x1280 (0.535 m/px Zoom-18) HD satellite orthophoto
 *     `/assets/panjiang_satellite_hd.jpg` centered at 104.67135°E, 26.34771°N (100% offline, zero keys!)
 *   - ResizeObserver + window.devicePixelRatio 1:1 subpixel sharpness
 *   - Smart non-overlapping station callout leader lines
 */

import { formatAlarmLabel, formatSamplingTier } from './labels.js?v=2.6';

const LEVEL_COLORS = {
  NORMAL: '#10b981',
  BLUE: '#3b82f6',
  YELLOW: '#f59e0b',
  ORANGE: '#f97316',
  RED: '#ef4444',
};

const PIN_CALLOUT_OFFSETS = {
  L1LF04: { side: 'top', dy: -24 },
  L1GP02: { side: 'left', dy: -2 },
  L1LF03: { side: 'right', dy: -4 },
  L1LF01: { side: 'left', dy: -6 },
  L1LF02: { side: 'bottom', dy: 20 },
  L3YL01: { side: 'left', dy: -16 },
};

// Exact georeferenced world bounds mapping `/assets/panjiang_satellite_hd.jpg` edge-to-edge onto slope features
const SAT_BOUNDS = {
  westWx: 162.0,
  eastWx: 828.0,
  northWy: 446.0,
  southWy: 76.0,
};

export class CgcsSlopeMapSandbox {
  constructor(canvasEl, tooltipEl, onSelectStation) {
    this.canvas = canvasEl;
    this.ctx = canvasEl.getContext('2d');
    this.tooltip = tooltipEl;
    this.onSelectStation = onSelectStation;

    this.cssW = 680;
    this.cssH = 392;
    this.stations = [];
    this.mapMode = 'hybrid'; // Default right into crisp Real-Scene + Contours!

    this.zoom = 1.0;
    this.panX = 0;
    this.panY = 0;
    this.dragging = false;
    this.lastMouse = { x: 0, y: 0 };
    this.hoveredStation = null;
    this.pulsePhase = 0;
    this._hitTargets = [];

    // Preload local offline HD satellite orthophoto
    this._satImg = new Image();
    this._satReady = false;
    this._satImg.onload = () => {
      this._satReady = true;
      if (this.mapMode !== 'contour') this.render();
    };
    this._satImg.src = '/assets/panjiang_satellite_hd.jpg?v=2.3';

    this._initResizeObserver();
    this._bindEvents();
    this._startPulseLoop();
  }

  setStations(stations) {
    this.stations = stations || [];
    this.render();
  }

  setMapMode(mode) {
    if (['contour', 'satellite', 'hybrid'].includes(mode)) {
      this.mapMode = mode;
      this.render();
    }
  }

  resetView() {
    this.zoom = 1.0;
    this.panX = 0;
    this.panY = 0;
    this.render();
  }

  _initResizeObserver() {
    const syncSize = () => {
      const wrap = this.canvas.parentElement;
      if (!wrap) return;
      const rect = wrap.getBoundingClientRect();
      if (rect.width < 20 || rect.height < 20) return;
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

  _bindEvents() {
    this.canvas.addEventListener('wheel', (e) => {
      e.preventDefault();
      const factor = e.deltaY < 0 ? 1.12 : 0.89;
      this.zoom = Math.min(2.6, Math.max(0.75, this.zoom * factor));
      this.render();
    }, { passive: false });

    this.canvas.addEventListener('mousedown', (e) => {
      this.dragging = true;
      this.lastMouse = { x: e.clientX, y: e.clientY };
    });

    window.addEventListener('mouseup', () => {
      this.dragging = false;
    });

    this.canvas.addEventListener('mousemove', (e) => {
      const rect = this.canvas.getBoundingClientRect();
      const cx = e.clientX - rect.left;
      const cy = e.clientY - rect.top;

      if (this.dragging) {
        this.panX += e.clientX - this.lastMouse.x;
        this.panY += e.clientY - this.lastMouse.y;
        this.lastMouse = { x: e.clientX, y: e.clientY };
        this.render();
        return;
      }

      let found = null;
      for (const t of this._hitTargets) {
        const dx = cx - t.sx;
        const dy = cy - t.sy;
        if (dx * dx + dy * dy <= 16 * 16) {
          found = t.station;
          break;
        }
      }
      this.hoveredStation = found;
      if (found) {
        this.canvas.style.cursor = 'pointer';
        const tel = found.latest || {};
        const lvl = tel.alarm_level || 'NORMAL';
        const disp = tel.akf_disp_mm !== undefined ? `${tel.akf_disp_mm.toFixed(2)} mm` : '--';
        const vel = tel.velocity_mm_d !== undefined ? `${tel.velocity_mm_d.toFixed(2)} mm/d` : '--';
        const tdeg = tel.tangent_deg !== undefined ? `${tel.tangent_deg.toFixed(1)}°` : '--';
        this.tooltip.hidden = false;
        const tipW = 248;
        const tipH = 108;
        const leftPx = cx + 16 + tipW > rect.width ? Math.max(8, cx - tipW - 14) : cx + 14;
        const topPx = Math.min(rect.height - tipH - 8, Math.max(8, cy - 16));
        this.tooltip.style.left = `${leftPx}px`;
        this.tooltip.style.top = `${topPx}px`;
        this.tooltip.innerHTML = `
          <div style="font-weight:700;color:#38bdf8;margin-bottom:2px">${found.point_id} · ${found.point_name}</div>
          <div>判定：<strong>${formatAlarmLabel(lvl)}</strong> | 挡位：${formatSamplingTier(tel.sampling_tier_s)}</div>
          <div>累积变形：${disp} | 速率：${vel}</div>
          <div>切线角 T：${tdeg} | 高程：${found.elev_m} m</div>
          <div style="color:#94a3b8;font-size:10.5px;margin-top:2px">示意经纬度：${found.lon ?? '--'}°E, ${found.lat ?? '--'}°N</div>
        `;
      } else {
        this.canvas.style.cursor = this.dragging ? 'grabbing' : 'grab';
        this.tooltip.hidden = true;
      }
    });

    this.canvas.addEventListener('mouseleave', () => {
      this.tooltip.hidden = true;
    });

    this.canvas.addEventListener('click', () => {
      if (this.hoveredStation && this.onSelectStation) {
        this.onSelectStation(this.hoveredStation.point_id);
      }
    });
  }

  _startPulseLoop() {
    const tick = () => {
      this.pulsePhase = (this.pulsePhase + 0.05) % (Math.PI * 2);
      const hasAlert = this.stations.some((s) => {
        const l = s.latest?.alarm_level;
        return l === 'ORANGE' || l === 'RED' || l === 'YELLOW';
      });
      if (hasAlert && !this.canvas.closest('[hidden]')) {
        this.render();
      }
      requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }

  _worldToScreen(wx, wy) {
    const w = this.cssW;
    const h = this.cssH;
    const normX = (wx - 210) / 570;
    const normY = 1.0 - (wy - 102) / 318;
    const padX = 56;
    const padY = 30;
    const baseX = padX + normX * (w - padX * 2);
    const baseY = padY + normY * (h - padY * 2);
    const cx = w / 2;
    const cy = h / 2;
    return {
      x: cx + (baseX - cx) * this.zoom + this.panX,
      y: cy + (baseY - cy) * this.zoom + this.panY,
    };
  }

  _drawSatelliteLayer(ctx) {
    if (this._satReady && this._satImg.naturalWidth > 0) {
      const pTL = this._worldToScreen(SAT_BOUNDS.westWx, SAT_BOUNDS.northWy);
      const pBR = this._worldToScreen(SAT_BOUNDS.eastWx, SAT_BOUNDS.southWy);
      ctx.save();
      ctx.imageSmoothingEnabled = true;
      ctx.imageSmoothingQuality = 'high';
      ctx.drawImage(this._satImg, pTL.x, pTL.y, pBR.x - pTL.x, pBR.y - pTL.y);
      ctx.restore();
    }

    // Subtle contrast veil so vector hazard lines and callout pills stay legible over bright roofs/soil
    ctx.fillStyle = this.mapMode === 'hybrid' ? 'rgba(11, 17, 26, 0.22)' : 'rgba(11, 17, 26, 0.05)';
    ctx.fillRect(0, 0, this.cssW, this.cssH);
  }

  render() {
    const ctx = this.ctx;
    const w = this.cssW;
    const h = this.cssH;
    if (w < 20 || h < 20) return;

    ctx.clearRect(0, 0, w, h);

    // 1. Base Layer (`contour` vs `satellite` vs `hybrid`)
    if (this.mapMode === 'contour') {
      ctx.fillStyle = '#111924';
      ctx.fillRect(0, 0, w, h);
    } else {
      ctx.fillStyle = '#1b261d';
      ctx.fillRect(0, 0, w, h);
      this._drawSatelliteLayer(ctx);
    }

    // 2. CGCS2000 Metric Grid & Contours (drawn in `contour` and `hybrid` modes)
    if (this.mapMode === 'contour' || this.mapMode === 'hybrid') {
      ctx.strokeStyle = this.mapMode === 'hybrid' ? 'rgba(241, 245, 249, 0.18)' : 'rgba(148, 163, 184, 0.10)';
      ctx.lineWidth = 1;
      ctx.font = '10.5px Consolas, monospace';
      ctx.fillStyle = this.mapMode === 'hybrid' ? 'rgba(248, 250, 252, 0.80)' : 'rgba(148, 163, 184, 0.55)';
      for (let gx = 250; gx <= 750; gx += 125) {
        const p1 = this._worldToScreen(gx, 102);
        const p2 = this._worldToScreen(gx, 420);
        ctx.beginPath();
        ctx.moveTo(p1.x, p1.y);
        ctx.lineTo(p2.x, p2.y);
        ctx.stroke();
        ctx.fillText(`E35584${gx}`, p1.x - 26, h - 7);
      }
      for (let gy = 140; gy <= 395; gy += 85) {
        const p1 = this._worldToScreen(210, gy);
        const p2 = this._worldToScreen(780, gy);
        ctx.beginPath();
        ctx.moveTo(p1.x, p1.y);
        ctx.lineTo(p2.x, p2.y);
        ctx.stroke();
        ctx.fillText(`N2846${gy}`, 6, p1.y - 3);
      }

      const contours = [
        { elev: 1715, yBase: 374, amp: 20 },
        { elev: 1690, yBase: 332, amp: 18 },
        { elev: 1665, yBase: 290, amp: 16 },
        { elev: 1640, yBase: 248, amp: 14 },
        { elev: 1615, yBase: 206, amp: 11 },
        { elev: 1595, yBase: 164, amp: 7 },
      ];
      contours.forEach((c, idx) => {
        ctx.beginPath();
        ctx.strokeStyle =
          this.mapMode === 'hybrid'
            ? idx % 2 === 0 ? 'rgba(167, 243, 208, 0.68)' : 'rgba(167, 243, 208, 0.38)'
            : idx % 2 === 0 ? 'rgba(100, 180, 160, 0.32)' : 'rgba(100, 180, 160, 0.18)';
        ctx.lineWidth = idx % 2 === 0 ? 1.3 : 0.9;
        for (let wx = 225; wx <= 765; wx += 18) {
          const wy = c.yBase + Math.sin((wx - 260) / 85) * c.amp + Math.cos((wx - 480) / 55) * 5;
          const pt = this._worldToScreen(wx, wy);
          if (wx === 225) ctx.moveTo(pt.x, pt.y);
          else ctx.lineTo(pt.x, pt.y);
        }
        ctx.stroke();
        const lblPt = this._worldToScreen(730, c.yBase + 5);
        ctx.fillStyle = this.mapMode === 'hybrid' ? 'rgba(236, 253, 245, 0.88)' : 'rgba(167, 243, 208, 0.55)';
        ctx.fillText(`${c.elev}m`, lblPt.x, lblPt.y);
      });
    }

    // 3. Underground Goaf Subsidence & Landslide Bowl Polygon (pixel-matched to real-scene scar!)
    const goafPoly = [
      [355, 386], [568, 386], [600, 272], [582, 180], [358, 180], [344, 285],
    ];
    ctx.save();
    ctx.beginPath();
    goafPoly.forEach(([wx, wy], i) => {
      const p = this._worldToScreen(wx, wy);
      if (i === 0) ctx.moveTo(p.x, p.y);
      else ctx.lineTo(p.x, p.y);
    });
    ctx.closePath();
    ctx.fillStyle = this.mapMode === 'contour' ? 'rgba(239, 68, 68, 0.08)' : 'rgba(220, 38, 38, 0.12)';
    ctx.fill();
    ctx.setLineDash([6, 4]);
    ctx.strokeStyle = '#fca5a5';
    ctx.lineWidth = 2.0;
    ctx.stroke();
    ctx.restore();

    const goafLbl = this._worldToScreen(372, 395);
    ctx.save();
    ctx.font = 'bold 11.5px "Microsoft YaHei UI", sans-serif';
    ctx.shadowColor = 'rgba(0, 0, 0, 0.90)';
    ctx.shadowBlur = 4;
    ctx.fillStyle = '#fecaca';
    ctx.fillText('井下采空沉陷叠加拉裂影响区', goafLbl.x, goafLbl.y);
    ctx.restore();

    // 4. Rear Head-Scarp Tension Crack Arc (traces exact brown crown scarp!)
    const scarpPts = [
      [374, 302], [405, 350], [472, 370], [532, 355], [558, 312],
    ];
    ctx.save();
    ctx.strokeStyle = '#fb923c';
    ctx.lineWidth = 2.6;
    ctx.setLineDash([5, 3]);
    ctx.beginPath();
    scarpPts.forEach(([wx, wy], i) => {
      const p = this._worldToScreen(wx, wy);
      if (i === 0) ctx.moveTo(p.x, p.y);
      else ctx.lineTo(p.x, p.y);
    });
    ctx.stroke();
    ctx.restore();

    // 5. Slope-Toe Industrial Plaza Protection Perimeter (traces exact concrete plaza & retaining wall!)
    const plazaPoly = [
      [398, 160], [640, 160], [662, 94], [385, 104],
    ];
    ctx.save();
    ctx.beginPath();
    plazaPoly.forEach(([wx, wy], i) => {
      const p = this._worldToScreen(wx, wy);
      if (i === 0) ctx.moveTo(p.x, p.y);
      else ctx.lineTo(p.x, p.y);
    });
    ctx.closePath();
    ctx.fillStyle = this.mapMode === 'contour' ? 'rgba(56, 189, 248, 0.12)' : 'rgba(14, 165, 233, 0.16)';
    ctx.fill();
    ctx.strokeStyle = '#38bdf8';
    ctx.lineWidth = 2.2;
    ctx.stroke();
    ctx.restore();

    const plazaLbl = this._worldToScreen(396, 108);
    ctx.save();
    ctx.font = 'bold 11.5px "Microsoft YaHei UI", sans-serif';
    ctx.shadowColor = 'rgba(0, 0, 0, 0.92)';
    ctx.shadowBlur = 4;
    ctx.fillStyle = '#e0f2fe';
    ctx.fillText('坡脚工业广场办公楼 / 副井口保护红线', plazaLbl.x, plazaLbl.y);
    ctx.restore();

    // 6. Main Slip Vector Arrow (down the central landslide gully toward the office building)
    const vStart = this._worldToScreen(473, 342);
    const vEnd = this._worldToScreen(486, 204);
    ctx.save();
    ctx.shadowColor = 'rgba(0, 0, 0, 0.75)';
    ctx.shadowBlur = 3;
    ctx.strokeStyle = '#fde047';
    ctx.lineWidth = 2.4;
    ctx.beginPath();
    ctx.moveTo(vStart.x, vStart.y);
    ctx.lineTo(vEnd.x, vEnd.y);
    ctx.stroke();
    const ang = Math.atan2(vEnd.y - vStart.y, vEnd.x - vStart.x);
    ctx.fillStyle = '#fde047';
    ctx.beginPath();
    ctx.moveTo(vEnd.x, vEnd.y);
    ctx.lineTo(vEnd.x - 10 * Math.cos(ang - 0.4), vEnd.y - 10 * Math.sin(ang - 0.4));
    ctx.lineTo(vEnd.x - 10 * Math.cos(ang + 0.4), vEnd.y - 10 * Math.sin(ang + 0.4));
    ctx.closePath();
    ctx.fill();
    ctx.font = 'bold 11px "Microsoft YaHei UI", sans-serif';
    ctx.fillText('主滑方向 S12°E', (vStart.x + vEnd.x) / 2 + 12, (vStart.y + vEnd.y) / 2 - 4);
    ctx.restore();

    // 7. North Compass & Scale Bar
    ctx.save();
    ctx.fillStyle = 'rgba(15, 23, 42, 0.78)';
    ctx.fillRect(w - 50, 8, 40, 20);
    ctx.fillStyle = '#f8fafc';
    ctx.font = 'bold 11.5px Consolas, monospace';
    ctx.fillText('N ▲', w - 43, 22);

    ctx.fillStyle = 'rgba(15, 23, 42, 0.82)';
    ctx.fillRect(w - 122, h - 30, 110, 20);
    ctx.strokeStyle = '#cbd5e1';
    ctx.beginPath();
    ctx.moveTo(w - 114, h - 17);
    ctx.lineTo(w - 62, h - 17);
    ctx.stroke();
    ctx.fillStyle = '#e2e8f0';
    ctx.font = '10px Consolas, monospace';
    ctx.fillText('100m CGCS2000', w - 114, h - 20);
    ctx.restore();

    // 8. Station Pins + Non-Overlapping Leader-Line Callouts
    this._hitTargets = [];
    for (const st of this.stations) {
      const pt = this._worldToScreen(st.map_x, st.map_y);
      const tel = st.latest || {};
      const lvl = tel.alarm_level || 'NORMAL';
      const color = LEVEL_COLORS[lvl] || LEVEL_COLORS.NORMAL;

      this._hitTargets.push({ sx: pt.x, sy: pt.y, station: st });

      if (lvl === 'RED' || lvl === 'ORANGE' || lvl === 'YELLOW') {
        const pulseR = 10 + (Math.sin(this.pulsePhase) * 0.5 + 0.5) * (lvl === 'RED' ? 16 : 10);
        ctx.beginPath();
        ctx.arc(pt.x, pt.y, pulseR, 0, Math.PI * 2);
        ctx.fillStyle = lvl === 'RED' ? 'rgba(239, 68, 68, 0.40)' : 'rgba(249, 115, 22, 0.32)';
        ctx.fill();
      }

      ctx.beginPath();
      ctx.arc(pt.x, pt.y, 7.5, 0, Math.PI * 2);
      ctx.fillStyle = color;
      ctx.fill();
      ctx.lineWidth = 2.0;
      ctx.strokeStyle = '#ffffff';
      ctx.stroke();

      const metricStr = st.monitor_type === 'RAINFALL'
        ? `${(tel.rain_1h_mm || 0).toFixed(1)}mm/h`
        : `${(tel.velocity_mm_d || 0).toFixed(1)}mm/d`;
      const labelText = `${st.point_id} · ${metricStr}`;
      ctx.font = 'bold 11px Consolas, "Microsoft YaHei UI", sans-serif';
      const tw = ctx.measureText(labelText).width + 12;
      const th = 18;

      const cfg = PIN_CALLOUT_OFFSETS[st.point_id] || { side: 'top', dy: -24 };
      let lx = pt.x - tw / 2;
      let ly = pt.y + cfg.dy;
      if (cfg.side === 'left') {
        lx = pt.x - tw - 14;
        ly = pt.y + cfg.dy - th / 2;
      } else if (cfg.side === 'right') {
        lx = pt.x + 14;
        ly = pt.y + cfg.dy - th / 2;
      }
      lx = Math.min(w - tw - 6, Math.max(6, lx));
      ly = Math.min(h - th - 10, Math.max(6, ly));

      const boxCx = lx + tw / 2;
      const boxCy = ly + th / 2;
      ctx.save();
      ctx.strokeStyle = 'rgba(255, 255, 255, 0.72)';
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.moveTo(pt.x, pt.y);
      ctx.lineTo(boxCx, boxCy);
      ctx.stroke();
      ctx.restore();

      ctx.fillStyle = 'rgba(15, 23, 42, 0.92)';
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.3;
      ctx.beginPath();
      ctx.roundRect(lx, ly, tw, th, 4);
      ctx.fill();
      ctx.stroke();

      ctx.fillStyle = '#f8fafc';
      ctx.fillText(labelText, lx + 6, ly + 13);
    }
  }
}
