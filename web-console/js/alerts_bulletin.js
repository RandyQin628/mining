/**
 * Page 3 (`/alerts`) — Daily Blasting Schedule Configurator, Priority-Sorted Alert Triage Queue,
 * and Zero-Double-Scroll <dialog> 5–10 Min Expert Verification & A4 Official Red-Header《险情快报》Workbench.
 */

import { formatAlarmLabel } from './labels.js?v=2.6';

const LEVEL_CN = {
  RED: '特急 · I级红色预警（立即撤人封控）',
  ORANGE: '紧急 · II级橙色预警（暂停坡脚作业）',
  YELLOW: '较重 · III级黄色预警（加密巡查）',
  BLUE: '一般 · IV级蓝色预警（关注跟踪）',
};

export class AlertsBulletinController {
  constructor(onSignedCallback, showToast) {
    this.onSignedCallback = onSignedCallback;
    this.showToast = showToast || (() => {});
    this.schedules = [];
    this.alerts = [];
    this.activeAlert = null;

    this.dialog = document.getElementById('bulletin-dialog');
    this.form = document.getElementById('bulletin-verify-form');
    this._bindEvents();
  }

  _bindEvents() {
    if (this.dialog) {
      this.dialog.addEventListener('close', () => {
        this.dialog.returnValue = '';
      });
    }

    const btnSaveSched = document.getElementById('btn-save-blast-sched');
    if (btnSaveSched) {
      btnSaveSched.addEventListener('click', async () => {
        const rows = document.querySelectorAll('.sched-row');
        const payload = [];
        rows.forEach((r) => {
          payload.push({
            slot_idx: Number(r.dataset.slot),
            enabled: r.querySelector('.sched-chk').checked,
            label: r.querySelector('.sched-label').value.trim() || '常规放炮窗',
            start_hhmm: r.querySelector('.sched-start').value || '12:00',
            end_hhmm: r.querySelector('.sched-end').value || '12:30',
          });
        });
        btnSaveSched.disabled = true;
        btnSaveSched.textContent = '同步中...';
        try {
          const res = await fetch('/api/config/blast-windows', {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ schedules: payload }),
          });
          const data = await res.json();
          this.renderSchedules(data.schedules || []);
          btnSaveSched.textContent = '✓ 已下发网关';
          this.showToast('✓ 每日固定放炮白名单时间窗已持久化并下发至 C99 网关内核');
          setTimeout(() => { btnSaveSched.textContent = '保存并下发网关'; }, 1800);
        } finally {
          btnSaveSched.disabled = false;
        }
      });
    }

    ['bf-expert-name', 'bf-opinion', 'bf-directive', 'bf-decision'].forEach((id) => {
      const el = document.getElementById(id);
      if (el) {
        el.addEventListener('input', () => {
          this._autoGrowTextareas();
          this._syncFormToA4Preview();
        });
      }
    });

    if (this.form) {
      this.form.addEventListener('submit', async (e) => {
        e.preventDefault();
        if (!this.activeAlert) return;
        const bid = Number(document.getElementById('bf-bulletin-id').value);
        const body = {
          expert_name: document.getElementById('bf-expert-name').value.trim(),
          decision_status: document.getElementById('bf-decision').value,
          expert_opinion: document.getElementById('bf-opinion').value.trim(),
          action_directive: document.getElementById('bf-directive').value.trim(),
        };
        const res = await fetch(`/api/alerts/${bid}/verify-bulletin`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
        if (res.ok) {
          const data = await res.json();
          this.activeAlert = data.bulletin;
          this._populateDialog(this.activeAlert);
          this.showToast(`✓《险情快报》${this.activeAlert.bulletin_no} 已正式签章入库（可点击打印/导出 A4 红头 PDF）`);
          if (this.onSignedCallback) await this.onSignedCallback();
        }
      });
    }

    document.getElementById('btn-print-a4')?.addEventListener('click', () => {
      window.print();
    });
  }

  _autoGrowTextareas() {
    ['bf-opinion', 'bf-directive'].forEach((id) => {
      const ta = document.getElementById(id);
      if (ta) {
        ta.style.height = 'auto';
        ta.style.height = `${Math.max(116, ta.scrollHeight + 12)}px`;
      }
    });
  }

  renderSchedules(schedules) {
    this.schedules = schedules || [];
    const wrap = document.getElementById('blast-schedule-editor');
    if (!wrap) return;
    wrap.innerHTML = this.schedules.map((s) => `
      <div class="sched-row" data-slot="${s.slot_idx}">
        <input type="checkbox" class="sched-chk" ${s.enabled ? 'checked' : ''} aria-label="启用时段">
        <input type="text" class="sched-label" value="${this._esc(s.label)}">
        <input type="time" class="sched-start" value="${this._esc(s.start_hhmm)}">
        <input type="time" class="sched-end" value="${this._esc(s.end_hhmm)}">
      </div>
    `).join('');
  }

  renderAlerts(alerts) {
    this.alerts = alerts || [];
    const tbody = document.getElementById('alerts-table-body');
    const badge = document.getElementById('nav-alert-badge');
    const pendingCnt = this.alerts.filter((a) => a.status === 'PENDING_REVIEW').length;

    if (badge) {
      badge.hidden = pendingCnt === 0;
      badge.textContent = String(pendingCnt);
    }
    if (!tbody) return;

    if (!this.alerts.length) {
      tbody.innerHTML = `
        <tr>
          <td colspan="7" style="text-align:center;color:var(--text-muted);padding:16px">
            当前全矿无橙/红色险情告警（可在右侧演练沙盒注入“盘江恒普987mm/d”或“喀斯特微破裂群”剧本体验签发流程）
          </td>
        </tr>
      `;
      return;
    }

    tbody.innerHTML = this.alerts.map((a) => {
      const isPending = a.status === 'PENDING_REVIEW';
      const slaStr = isPending
        ? '<span style="color:#d97706;font-weight:700;white-space:nowrap">待5–10min复核</span>'
        : `<span style="color:#059669;font-weight:700;white-space:nowrap">✓ 已签发 (${Math.floor(a.sla_elapsed_sec / 60)}分${a.sla_elapsed_sec % 60}秒)</span>`;
      const sirenTxt = a.siren_triggered ? '120dB号角已鸣响' : '待命(未鸣号角)';
      return `
        <tr>
          <td style="white-space:nowrap"><code>${this._esc(a.bulletin_no)}</code></td>
          <td>
            <strong>${this._esc(a.point_id)} · ${this._esc(a.point_name)}</strong><br>
            <span class="st-sub">${this._esc(a.mechanism_type)}</span>
          </td>
          <td><span class="lvl-pill lvl-${a.alarm_level}">${formatAlarmLabel(a.alarm_level)}</span></td>
          <td style="font-family:var(--font-mono);white-space:nowrap">
            ${Number(a.peak_disp_mm).toFixed(2)} mm / <strong>${Number(a.peak_velocity_mm_d).toFixed(2)} mm/d</strong><br>
            T = ${Number(a.tangent_deg).toFixed(1)}°
          </td>
          <td><span style="white-space:nowrap">${sirenTxt}</span><br><span class="st-sub">${this._esc(a.auto_voice_call_status)}</span></td>
          <td>${slaStr}</td>
          <td>
            <button type="button" class="${isPending ? 'btn-danger-sm' : 'btn-secondary'} btn-open-bulletin" data-id="${a.id}">
              ${isPending ? '复核签发快报' : '查阅/打印快报'}
            </button>
          </td>
        </tr>
      `;
    }).join('');

    tbody.querySelectorAll('.btn-open-bulletin').forEach((btn) => {
      btn.addEventListener('click', () => {
        const id = Number(btn.dataset.id);
        const found = this.alerts.find((x) => x.id === id);
        if (found) this.openModalForAlert(found);
      });
    });
  }

  openModalForAlert(alertObj) {
    this.activeAlert = alertObj;
    if (this.dialog && !this.dialog.open) {
      this.dialog.showModal();
    }
    this._populateDialog(alertObj);
    const previewWrap = document.getElementById('a4-preview-wrapper');
    if (previewWrap) previewWrap.scrollTop = 0;
  }

  _populateDialog(a) {
    document.getElementById('bf-bulletin-id').value = String(a.id);
    if (a.expert_name) {
      document.getElementById('bf-expert-name').value = a.expert_name;
    }

    const defaultOpinion = a.mechanism_type.includes('C2')
      ? `经核查 ${a.point_id}（${a.point_name}）多源序列：网关已排除矿山同步爆破干扰，灰岩锁固段天然微破裂事件激增至背景基线的 ${Number(a.ms_surge_ratio).toFixed(1)} 倍，伴随主控裂隙单调张开 ${Number(a.peak_disp_mm).toFixed(2)} mm，符合喀斯特采动陡崖脆性剪断前兆特征。`
      : `经核查 ${a.point_id}（${a.point_name}）实测序列：网关已完成多点爆破否决与Hampel野值滤波，受前期有效降雨（Re=${Number(a.effective_rain_mm).toFixed(1)} mm）与井下采空沉陷叠加影响，累积变形达 ${Number(a.peak_disp_mm).toFixed(2)} mm，变形速率跃升至 ${Number(a.peak_velocity_mm_d).toFixed(2)} mm/d，SKLGP改进切线角达 ${Number(a.tangent_deg).toFixed(1)}°，已进入加速变形阶段。`;

    const defaultDirective = a.alarm_level === 'RED'
      ? '建议矿方安全生产调度中心立即启动《矿山地质灾害I级红色应急响应》：1. 立即撤离坡脚工业广场办公区、副井口及威胁扇面内全部作业人员；2. 设立硬质警戒封控线严禁人员车辆回流；3. 保持10秒/次极速加密监测跟踪变形趋势。'
      : '建议矿方调度中心启动《II级橙色应急响应》：暂停坡脚危险区地面施工作业，指派地测防治水科人员在安全视距外核查后缘裂缝扩展情况，做好随时撤人准备。';

    document.getElementById('bf-opinion').value = a.expert_opinion || defaultOpinion;
    document.getElementById('bf-directive').value = a.action_directive || defaultDirective;

    document.getElementById('a4-doc-no').textContent = a.bulletin_no;
    document.getElementById('a4-urgency').textContent = LEVEL_CN[a.alarm_level] || a.alarm_level;
    document.getElementById('a4-point-name').textContent = `${a.point_id} · ${a.point_name}`;
    document.getElementById('a4-trigger-time').textContent = a.trigger_time_bj || '--';
    document.getElementById('a4-mech').textContent = a.mechanism_type;
    document.getElementById('a4-level-text').textContent = LEVEL_CN[a.alarm_level] || a.alarm_level;
    document.getElementById('a4-peak-disp').textContent = `${Number(a.peak_disp_mm).toFixed(2)} mm`;
    document.getElementById('a4-peak-vel').textContent = `${Number(a.peak_velocity_mm_d).toFixed(2)} mm/d`;
    document.getElementById('a4-tdeg').textContent = `${Number(a.tangent_deg).toFixed(1)} °`;
    document.getElementById('a4-env-factor').textContent =
      `有效雨量 Re=${Number(a.effective_rain_mm).toFixed(1)} mm | 微震突增比 ${Number(a.ms_surge_ratio).toFixed(1)}×`;
    document.getElementById('a4-auto-receipt').textContent =
      `${a.siren_triggered ? '现场网关本地120dB声光报警器已毫秒级触发；' : ''}${a.auto_voice_call_status}`;

    this._syncFormToA4Preview();
    requestAnimationFrame(() => this._autoGrowTextareas());

    const signedBanner = document.getElementById('dlg-signed-banner');
    const submitBtn = document.getElementById('btn-submit-bulletin');
    const redStamp = document.getElementById('a4-red-stamp');

    if (a.status !== 'PENDING_REVIEW') {
      const slaTxt = `${Math.floor(a.sla_elapsed_sec / 60)}分${a.sla_elapsed_sec % 60}秒（≤10min SLA达标）`;
      document.getElementById('a4-signer').textContent = a.expert_name;
      document.getElementById('a4-sla').textContent = slaTxt;
      document.getElementById('a4-verify-time').textContent = a.verified_time_bj || '已签发';
      if (signedBanner) {
        signedBanner.hidden = false;
        signedBanner.textContent = `✓ 本快报已于 ${a.verified_time_bj} 正式签章归档入库（耗时 ${slaTxt}）`;
      }
      if (submitBtn) {
        submitBtn.classList.add('is-signed');
        submitBtn.textContent = '✓ 已签章入库（修改后可重签更新）';
      }
      if (redStamp) redStamp.hidden = false;
    } else {
      document.getElementById('a4-sla').textContent = '专家会商复核中';
      document.getElementById('a4-verify-time').textContent = '待签章签发';
      if (signedBanner) signedBanner.hidden = true;
      if (submitBtn) {
        submitBtn.classList.remove('is-signed');
        submitBtn.textContent = '正式签章签发《险情快报》入库';
      }
      if (redStamp) redStamp.hidden = true;
    }
  }

  _syncFormToA4Preview() {
    document.getElementById('a4-signer').textContent = document.getElementById('bf-expert-name').value || '待签发';
    document.getElementById('a4-opinion-body').textContent = document.getElementById('bf-opinion').value;
    document.getElementById('a4-directive-body').textContent = document.getElementById('bf-directive').value;
  }

  _esc(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }
}
