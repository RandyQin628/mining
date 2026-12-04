/**
 * MineShield Stage 2 — Main SPA State, Legal Role Firewall, Toast Feedback, WebSocket Bus & Router
 */

import { CgcsSlopeMapSandbox } from './map_sandbox.js';
import { SynchronizedFourTrackChart } from './charts.js';
import { AlertsBulletinController } from './alerts_bulletin.js';
import { DevicesKa59Controller } from './devices_ka59.js';

const LEVEL_RANK = { NORMAL: 0, BLUE: 1, YELLOW: 2, ORANGE: 3, RED: 4 };
const LEVEL_TEXT = {
  NORMAL: '正常',
  BLUE: 'IV级蓝',
  YELLOW: 'III级黄',
  ORANGE: 'II级橙',
  RED: 'I级红(撤人)',
};

const SCENARIO_LABELS = {
  sync_blast_step: '剧本01 · 4节点同步放炮与1.50mm台阶剥离',
  panjiang_987: '剧本02 · 盘江恒普987.00mm/d临滑红警',
  offline_wiresnap: '剧本03 · 4G断网号角逃生与ACK补传',
  karst_swarm: '剧本04 · 喀斯特硬岩16×微破裂群红警',
};

class MineShieldApp {
  constructor() {
    this.route = this._detectInitialRoute();
    this.role = 'mine';
    this.selectedPointId = 'L1LF04';
    this.overviewData = null;
    this.lastCompletedScenario = null;
    this._toastTimer = null;

    const boundToast = (msg) => this.showToast(msg);

    this.mapSandbox = new CgcsSlopeMapSandbox(
      document.getElementById('cgcs-map-canvas'),
      document.getElementById('map-tooltip'),
      (pointId) => {
        this.selectedPointId = pointId;
        this.switchRoute('analysis');
      }
    );

    this.fourTrackChart = new SynchronizedFourTrackChart(
      document.getElementById('sync-4track-canvas'),
      document.getElementById('chart-hover-readout')
    );

    this.alertsCtrl = new AlertsBulletinController(async () => {
      await this.refreshAll();
    }, boundToast);

    this.devicesCtrl = new DevicesKa59Controller(async () => {
      await this.refreshOverview();
    }, boundToast);

    this._bindGlobalControls();
    this._syncThemeLabel();
    this.switchRoute(this.route, false);
    this.refreshAll();
    this._loadBlastSchedules();
    this._connectWebSocket();
  }

  showToast(message, durationMs = 2800) {
    const el = document.getElementById('global-toast');
    if (!el) return;
    el.textContent = message;
    el.hidden = false;
    clearTimeout(this._toastTimer);
    this._toastTimer = setTimeout(() => {
      el.hidden = true;
    }, durationMs);
  }

  _detectInitialRoute() {
    const p = window.location.pathname.replace(/^\//, '').trim();
    if (['overview', 'analysis', 'alerts', 'devices'].includes(p)) return p;
    return 'overview';
  }

  _bindGlobalControls() {
    document.querySelectorAll('.nav-tab').forEach((btn) => {
      btn.addEventListener('click', () => {
        this.switchRoute(btn.dataset.route, true);
      });
    });

    document.querySelectorAll('.seg-btn[data-role]').forEach((btn) => {
      btn.addEventListener('click', () => {
        this.role = btn.dataset.role;
        document.querySelectorAll('.seg-btn[data-role]').forEach((b) => {
          b.classList.toggle('active', b.dataset.role === this.role);
        });
        const ind = document.getElementById('ov-role-indicator');
        if (ind) {
          ind.textContent = this.role === 'expert' ? '内部地质专家复核态' : '矿方安全视图';
          ind.className = this.role === 'expert' ? 'badge-expert' : 'badge-muted';
        }
        this.showToast(
          this.role === 'expert'
            ? '已切换至【内部专家视图】：已解锁 1/v 收敛诊断与微震比（仅限内部研判）'
            : '已切换至【矿方调度视图】：已物理隔离 1/v 指标，符合法务免责边界'
        );
        this.refreshAll();
      });
    });

    document.getElementById('btn-theme-toggle')?.addEventListener('click', () => {
      const meta = document.getElementById('meta-color-scheme');
      const next = meta.content === 'dark' ? 'light' : 'dark';
      meta.content = next;
      try { localStorage.setItem('mineshield-scheme', next); } catch (e) {}
      this._syncThemeLabel();
      this.fourTrackChart.render();
    });

    const btnDrawer = document.getElementById('btn-sandbox-toggle');
    const txtDrawer = document.getElementById('sandbox-toggle-text');
    const shell = document.getElementById('workspace-shell');
    if (btnDrawer && shell) {
      btnDrawer.addEventListener('click', () => {
        const collapsed = shell.classList.toggle('drawer-collapsed');
        btnDrawer.classList.toggle('is-open', !collapsed);
        btnDrawer.setAttribute('aria-expanded', String(!collapsed));
        if (txtDrawer) txtDrawer.textContent = collapsed ? '展开沙盒 ◂' : '演练沙盒 ▸';
      });
    }

    document.getElementById('chk-sat-grid')?.addEventListener('change', (e) => {
      this.mapSandbox.setSatGrid(e.target.checked);
    });
    document.getElementById('btn-map-reset')?.addEventListener('click', () => {
      this.mapSandbox.resetView();
    });

    const sel = document.getElementById('an-station-select');
    if (sel) {
      sel.addEventListener('change', () => {
        this.selectedPointId = sel.value;
        this.refreshAnalysis();
      });
    }
    document.getElementById('btn-refresh-chart')?.addEventListener('click', () => {
      this.refreshAnalysis();
    });

    document.getElementById('btn-jump-alerts')?.addEventListener('click', () => {
      this.switchRoute('alerts', true);
      const firstPending = (this.overviewData?.alerts || []).find((a) => a.status === 'PENDING_REVIEW')
        || (this.overviewData?.alerts || [])[0];
      if (firstPending) {
        this.alertsCtrl.openModalForAlert(firstPending);
      }
    });
    document.getElementById('btn-ack-siren')?.addEventListener('click', async () => {
      await fetch('/api/siren/acknowledge', { method: 'POST' });
      this.showToast('✓ 值班长已确认消音本地声光警报横幅');
      await this.refreshOverview();
    });

    document.querySelectorAll('.scenario-card-btn').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const sc = btn.dataset.scenario;
        if (sc === 'karst_swarm') this.selectedPointId = 'L1LF02';
        else if (sc === 'offline_wiresnap') this.selectedPointId = 'L1LF03';
        else this.selectedPointId = 'L1LF04';

        const selEl = document.getElementById('an-station-select');
        if (selEl && selEl.value !== this.selectedPointId) selEl.value = this.selectedPointId;

        this.lastCompletedScenario = sc;
        this._updateScenarioCards(sc);
        this.showToast(`▶ 正在通过 C99 内核注入：${SCENARIO_LABELS[sc] || sc}`);
        await fetch(`/api/sandbox/play/${sc}`, { method: 'POST' });
      });
    });

    document.getElementById('btn-sandbox-reset')?.addEventListener('click', async () => {
      await fetch('/api/sandbox/reset', { method: 'POST' });
      this.selectedPointId = 'L1LF04';
      this.lastCompletedScenario = null;
      this._updateScenarioCards(null);
      this.showToast('↺ 已清空告警并恢复全矿平稳蠕变初始基线');
      await this.refreshAll();
    });
  }

  _updateScenarioCards(activeScenario) {
    document.querySelectorAll('.scenario-card-btn').forEach((btn) => {
      const sc = btn.dataset.scenario;
      const stateSpan = btn.querySelector('[data-sc-state]');
      const isStreaming = activeScenario === sc;
      const isLast = !isStreaming && this.lastCompletedScenario === sc;
      btn.classList.toggle('is-streaming', isStreaming);
      btn.classList.toggle('is-last-run', isLast);
      if (stateSpan) {
        stateSpan.textContent = isStreaming ? '⏳ 推流中...' : isLast ? '✓ 已注入' : '▶ 注入';
      }
    });
  }

  _syncThemeLabel() {
    const meta = document.getElementById('meta-color-scheme');
    const lbl = document.getElementById('theme-label');
    if (lbl && meta) {
      lbl.textContent = meta.content === 'dark' ? '夜间全暗态' : '深浅混合态';
    }
  }

  switchRoute(route, pushHistory = true) {
    this.route = route;
    document.querySelectorAll('.nav-tab').forEach((t) => {
      t.classList.toggle('active', t.dataset.route === route);
    });
    ['overview', 'analysis', 'alerts', 'devices'].forEach((r) => {
      const sec = document.getElementById(`view-${r}`);
      if (sec) sec.hidden = r !== route;
    });
    if (pushHistory) {
      window.history.replaceState({}, '', route === 'overview' ? '/' : `/${route}`);
    }
    if (route === 'overview') requestAnimationFrame(() => this.mapSandbox.render());
    if (route === 'analysis') this.refreshAnalysis();
    if (route === 'devices') this.devicesCtrl.refreshKa59Packets();
  }

  async _loadBlastSchedules() {
    const res = await fetch('/api/config/blast-windows');
    if (res.ok) {
      const data = await res.json();
      this.alertsCtrl.renderSchedules(data.schedules || []);
    }
  }

  async refreshAll() {
    await this.refreshOverview();
    await this.refreshAnalysis();
    if (this.route === 'devices') {
      await this.devicesCtrl.refreshKa59Packets();
    }
  }

  async refreshOverview() {
    const res = await fetch(`/api/overview?role=${this.role}`);
    if (!res.ok) return;
    const data = await res.json();
    this.overviewData = data;

    const sel = document.getElementById('an-station-select');
    if (sel && sel.options.length === 0) {
      sel.innerHTML = data.stations.map(
        (s) => `<option value="${s.point_id}">${s.point_id} — ${s.point_name}</option>`
      ).join('');
      sel.value = this.selectedPointId;
    } else if (sel) {
      sel.value = this.selectedPointId;
    }

    document.getElementById('hdr-blast-count').textContent = String(data.blast_veto_count);
    document.getElementById('ov-blast-count').textContent = `${data.blast_veto_count} 次`;
    document.getElementById('overview-provenance').textContent = data.mine.provenance;

    let highestLvl = 'NORMAL';
    let highestDzt = 4;
    for (const st of data.stations) {
      const lvl = st.latest?.alarm_level || 'NORMAL';
      if ((LEVEL_RANK[lvl] || 0) > (LEVEL_RANK[highestLvl] || 0)) {
        highestLvl = lvl;
        highestDzt = st.latest?.dzt_level_code ?? 4;
      }
    }
    const elHigh = document.getElementById('ov-highest-level');
    elHigh.textContent = LEVEL_TEXT[highestLvl] || highestLvl;
    elHigh.style.color = highestLvl === 'RED' ? '#dc2626' : highestLvl === 'ORANGE' ? '#ea580c' : '';
    document.getElementById('ov-highest-sub').textContent = `DZ/T 0450 码: ${highestDzt}`;

    const link = data.link || {};
    document.getElementById('ov-ack-stat').textContent = link.offline_simulated ? '断网缓存中' : '100% 闭环';
    document.getElementById('ov-spool-sub').textContent =
      `待发:${link.spooler_backlog || 0} | ACK:${link.cloud_ack_total || 0}`;

    const sirenBanner = document.getElementById('siren-banner');
    if (data.siren?.active) {
      sirenBanner.hidden = false;
      document.getElementById('siren-banner-text').textContent =
        `I级红色警报（网关本地120dB号角已鸣响）：${data.siren.reason}`;
    } else {
      sirenBanner.hidden = true;
    }

    const runBadge = document.getElementById('sandbox-run-badge');
    if (runBadge) {
      if (data.active_scenario) {
        runBadge.className = 'badge-running';
        runBadge.textContent = '推流中';
      } else {
        runBadge.className = 'badge-idle';
        runBadge.textContent = '待命';
      }
    }
    this._updateScenarioCards(data.active_scenario);

    this.mapSandbox.setStations(data.stations);

    const listWrap = document.getElementById('ov-station-list');
    if (listWrap) {
      listWrap.innerHTML = data.stations.map((st) => {
        const tel = st.latest || {};
        const lvl = tel.alarm_level || 'NORMAL';
        const valLine = st.monitor_type === 'RAINFALL'
          ? `雨强 ${(tel.rain_1h_mm || 0).toFixed(1)} mm/h<br>Re ${(tel.effective_rain_mm || 0).toFixed(1)} mm`
          : `${(tel.akf_disp_mm || 0).toFixed(2)} mm<br><strong>${(tel.velocity_mm_d || 0).toFixed(2)} mm/d</strong>`;

        // Distinct inline diagnostics visible ONLY in Expert View (strictly absent in Mine View!)
        let expertTag = '';
        if (this.role === 'expert' && tel.expert_internal_1v_diag) {
          const d = tel.expert_internal_1v_diag;
          if (d.model === 'C2_KARST_MS_COUPLED') {
            expertTag = `<div class="st-expert-inline">[专家C2] 背景微震:${d.bg_ms_rate} | 突增比:${d.ms_surge_ratio}×</div>`;
          } else {
            expertTag = `<div class="st-expert-inline">[专家1/v] 1/v:${d.inv_v_d_per_mm ?? '--'} | R²:${d.r2 ?? '--'}</div>`;
          }
        }

        return `
          <div class="station-row-item" data-pid="${st.point_id}">
            <div class="minw-0">
              <div class="st-title">${st.point_id} · ${st.point_name}</div>
              <div class="st-sub">${st.desc}</div>
              ${expertTag}
            </div>
            <div class="st-metrics">${valLine}</div>
            <div><span class="lvl-pill lvl-${lvl}">${lvl}</span></div>
          </div>
        `;
      }).join('');

      listWrap.querySelectorAll('.station-row-item').forEach((row) => {
        row.addEventListener('click', () => {
          this.selectedPointId = row.dataset.pid;
          this.switchRoute('analysis', true);
        });
      });
    }

    const feedEl = document.getElementById('ov-event-feed');
    if (feedEl) {
      const items = [];
      (data.downlink_cmds || []).slice(0, 4).forEach((c) => {
        items.push(`<li><strong>[${c.kind}]</strong> <code>${this._esc(c.cmd)}</code></li>`);
      });
      (data.blast_events || []).slice(0, 4).forEach((b) => {
        items.push(`<li><strong>[爆破护盾]</strong> ${this._esc(b.summary)}</li>`);
      });
      feedEl.innerHTML = items.join('') || '<li>系统平稳运行中</li>';
    }

    const alertsRes = await fetch('/api/alerts');
    if (alertsRes.ok) {
      const aJson = await alertsRes.json();
      this.alertsCtrl.renderAlerts(aJson.alerts || []);
    }
    this.devicesCtrl.renderMqttStatus(data.mqtt);
    this.devicesCtrl.renderStationHealth(data.stations);
  }

  async refreshAnalysis() {
    const res = await fetch(`/api/timeseries/${this.selectedPointId}?role=${this.role}&limit=100`);
    if (!res.ok) return;
    const data = await res.json();
    document.getElementById('an-provenance').textContent = `数据说明：${data.provenance}`;

    const sArr = data.series || [];
    const last = sArr[sArr.length - 1];
    if (last) {
      document.getElementById('an-val-disp').textContent = `${last.akf_disp_mm.toFixed(2)} mm`;
      document.getElementById('an-sub-step').textContent = `已扣爆破台阶 ${last.blast_step_mm.toFixed(2)} mm`;
      document.getElementById('an-val-vel').textContent = `${last.velocity_mm_d.toFixed(2)} mm/d`;
      document.getElementById('an-sub-vconst').textContent = `基准 v_eff: ${last.v_const_eff_mm_d.toFixed(2)} mm/d`;
      document.getElementById('an-val-tdeg').textContent = `${last.tangent_deg.toFixed(1)} °`;
      document.getElementById('an-sub-gate').textContent =
        last.gated_by_min_disp ? '<10mm 门槛防误报钳位中' : '门槛 10.0 mm 已满足';
      document.getElementById('an-val-rain').textContent = `Re ${last.effective_rain_mm.toFixed(1)} mm`;
      document.getElementById('an-sub-ms').textContent =
        `雨强 ${last.rain_1h_mm.toFixed(1)} | 微破裂 ${last.ms_event_cnt}次`;
      document.getElementById('an-val-level').innerHTML = `<span class="lvl-pill lvl-${last.alarm_level}">${last.alarm_level}</span>`;
      document.getElementById('an-sub-tier').textContent = `DZ/T 0450 档位: ${last.sampling_tier_s}s/次`;
    }

    this.fourTrackChart.setData(data);

    const expertPanel = document.getElementById('expert-only-1v-panel');
    const expertBody = document.getElementById('expert-1v-content');
    if (this.role === 'expert' && last && last.expert_internal_1v_diag) {
      expertPanel.hidden = false;
      const d = last.expert_internal_1v_diag;
      if (d.model === 'C2_KARST_MS_COUPLED') {
        expertBody.innerHTML = `
          <div class="kpi-box-flat"><span class="kpi-label">专有模型分支</span><strong>C2 喀斯特锁固段脆性模型</strong></div>
          <div class="kpi-box-flat"><span class="kpi-label">背景微破裂中位率</span><strong>${d.bg_ms_rate ?? '--'} 次/窗</strong></div>
          <div class="kpi-box-flat"><span class="kpi-label">当前微破裂突增倍数</span><strong>${d.ms_surge_ratio ?? '--'} ×</strong></div>
          <div class="kpi-box-flat"><span class="kpi-label">法务合规校验</span><strong class="text-teal">禁输出失稳倒计时</strong></div>
        `;
      } else {
        expertBody.innerHTML = `
          <div class="kpi-box-flat"><span class="kpi-label">逆速率 1/v (d/mm)</span><strong>${d.inv_v_d_per_mm ?? '速率平稳未入窗'}</strong></div>
          <div class="kpi-box-flat"><span class="kpi-label">1/v 线性回归斜率</span><strong>${d.slope_1v ?? '--'}</strong></div>
          <div class="kpi-box-flat"><span class="kpi-label">收敛决定系数 R²</span><strong>${d.r2 ?? '--'}</strong></div>
          <div class="kpi-box-flat"><span class="kpi-label">收敛定性辅助参考</span><strong>${d.converging_warning ? '加速收敛趋势明显' : '未见显著线性收敛'}</strong></div>
        `;
      }
    } else {
      expertPanel.hidden = true;
      expertBody.innerHTML = '';
    }
  }

  _connectWebSocket() {
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const wsUrl = `${proto}//${window.location.host}/ws/live`;
    const dot = document.getElementById('ws-live-dot');

    const ws = new WebSocket(wsUrl);
    ws.addEventListener('open', () => {
      if (dot) dot.classList.add('online');
    });
    ws.addEventListener('message', async (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === 'scenario_status' && msg.state === 'completed' && this.lastCompletedScenario) {
          this.showToast(`✓ 演练推流完成：${SCENARIO_LABELS[this.lastCompletedScenario] || this.lastCompletedScenario}`);
        }
      } catch (e) {}
      await this.refreshOverview();
      if (this.route === 'analysis') await this.refreshAnalysis();
      if (this.route === 'devices') await this.devicesCtrl.refreshKa59Packets();
    });
    ws.addEventListener('close', () => {
      if (dot) dot.classList.remove('online');
      setTimeout(() => this._connectWebSocket(), 2500);
    });
  }

  _esc(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');
  }
}

window.addEventListener('DOMContentLoaded', () => {
  window.__mineshieldApp = new MineShieldApp();
});
