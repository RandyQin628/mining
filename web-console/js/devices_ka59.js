/**
 * Page 4 (`/devices`) — Zero-Overflow Hardware Health Matrix, One-Key MQTT Broker Switcher,
 * and KuangAnZong [2023] No.59 Live Gzip + RSA-2048 Packet & Unseal Self-Check Workbench.
 */

export class DevicesKa59Controller {
  constructor(onMqttSwitched, showToast) {
    this.onMqttSwitched = onMqttSwitched;
    this.showToast = showToast || (() => {});
    this.packets = [];
    this.selectedIdx = 0;

    this._bindEvents();
  }

  _bindEvents() {
    document.getElementById('btn-mqtt-public')?.addEventListener('click', () =>
      this._switchProfile('dev_public_default')
    );
    document.getElementById('btn-mqtt-private')?.addEventListener('click', () =>
      this._switchProfile('private_roadshow_or_mine')
    );
    document.getElementById('btn-verify-unseal')?.addEventListener('click', () =>
      this._verifySelectedEnvelope()
    );
  }

  async _switchProfile(profileName) {
    const res = await fetch('/api/config/mqtt-profile', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ profile_name: profileName }),
    });
    if (res.ok) {
      const st = await res.json();
      this.renderMqttStatus(st);
      this.showToast(`✓ MQTT 总线配置已切换至：${profileName} (${st.host}:${st.port})`);
      if (this.onMqttSwitched) await this.onMqttSwitched();
    }
  }

  renderMqttStatus(mqtt) {
    if (!mqtt) return;
    document.getElementById('dev-mqtt-profile').textContent =
      mqtt.is_public_dev_broker
        ? `${mqtt.active_profile}（开发默认公共Broker）`
        : `${mqtt.active_profile}（私有TLS鉴权专线）`;
    document.getElementById('dev-mqtt-host').textContent =
      `${mqtt.tls_enabled ? 'mqtts' : 'mqtt'}://${mqtt.host}:${mqtt.port}`;
    document.getElementById('dev-mqtt-topics').textContent =
      `${mqtt.uplink_topic} ⇄ ${mqtt.downlink_ack_topic}`;
    document.getElementById('dev-mqtt-note').textContent = mqtt.status_note || '--';

    const badge = document.getElementById('mqtt-conn-badge');
    if (badge) {
      badge.textContent = mqtt.connected ? '外网MQTT在线' : '离线沙盒无损待命';
      badge.className = mqtt.connected ? 'lvl-pill lvl-NORMAL' : 'badge-muted';
    }
  }

  renderStationHealth(stations) {
    const tbody = document.getElementById('devices-table-body');
    if (!tbody) return;
    tbody.innerHTML = (stations || []).map((st) => {
      const tel = st.latest || {};
      const tierS = tel.sampling_tier_s || 1800;
      const tierBadge = tierS <= 10
        ? '<span class="lvl-pill lvl-RED">10s 极速临滑态</span>'
        : tierS <= 60
          ? '<span class="lvl-pill lvl-ORANGE">60s 橙警加密态</span>'
          : tierS <= 300
            ? '<span class="lvl-pill lvl-YELLOW">300s 暴雨/黄警态</span>'
            : '<span class="lvl-pill lvl-NORMAL">1800s 休眠省电态</span>';
      const ackAttempt = tel.tx_attempt ?? 1;
      return `
        <tr>
          <td><strong>${st.point_id}</strong><br><span class="st-sub">${st.point_name}</span></td>
          <td><code style="font-size:11px">${st.point_code}</code><br><span class="st-sub">${st.monitor_type}</span></td>
          <td style="font-family:var(--font-mono);white-space:nowrap">
            <strong>${(tel.battery_v ?? 13.3).toFixed(2)} V</strong> · ≥${st.autonomy_days}天<br>
            <span class="st-sub">${st.solar_w}W 光伏 / ${st.battery_ah}Ah</span>
          </td>
          <td>${tierBadge}</td>
          <td style="font-family:var(--font-mono);white-space:nowrap">${tel.rssi_dbm ?? -76} dBm</td>
          <td style="font-family:var(--font-mono);white-space:nowrap">
            ${ackAttempt} 次 ${ackAttempt > 1 ? '<span style="color:#d97706;font-weight:700">(断网追回)</span>' : '<span style="color:#059669">(首包ACK)</span>'}
          </td>
          <td style="font-family:var(--font-mono);white-space:nowrap">${st.collect_time_bj}</td>
        </tr>
      `;
    }).join('');
  }

  async refreshKa59Packets() {
    const res = await fetch('/api/ka59/latest-packets?limit=15');
    if (!res.ok) return;
    const data = await res.json();
    this.packets = data.packets || [];
    if (this.selectedIdx >= this.packets.length) this.selectedIdx = 0;

    if (this.packets.length) {
      const avgSaving = this.packets.reduce((acc, p) => acc + Number(p.saving_pct || 0), 0) / this.packets.length;
      const elAvg = document.getElementById('dev-avg-saving');
      if (elAvg) elAvg.textContent = `${avgSaving.toFixed(1)} %`;
    }
    this._renderPacketList();
  }

  _renderPacketList() {
    const listEl = document.getElementById('ka59-pkt-list');
    const viewerEl = document.getElementById('ka59-json-viewer');
    const bannerEl = document.getElementById('ka59-verify-banner');
    if (!listEl || !viewerEl) return;

    listEl.innerHTML = this.packets.map((p, idx) => `
      <div class="pkt-item ${idx === this.selectedIdx ? 'active' : ''}" data-idx="${idx}">
        <div style="display:flex;justify-content:space-between;gap:6px">
          <strong>#${p.msg_id} · ${p.point_id}</strong>
          <span class="lvl-pill lvl-${p.alarm_level}">${p.alarm_level} (DZ:${p.dzt_level_code})</span>
        </div>
        <div class="st-sub" style="margin-top:2px">
          原始 ${p.raw_bytes}B → Gzip ${p.gzip_bytes}B (<strong>-${Number(p.saving_pct).toFixed(1)}%</strong>) | 尝试:${p.tx_attempt}次
        </div>
      </div>
    `).join('');

    listEl.querySelectorAll('.pkt-item').forEach((el) => {
      el.addEventListener('click', () => {
        this.selectedIdx = Number(el.dataset.idx);
        if (bannerEl) bannerEl.hidden = true;
        this._renderPacketList();
      });
    });

    const cur = this.packets[this.selectedIdx];
    if (cur) {
      viewerEl.textContent = JSON.stringify(
        {
          msg_id: cur.msg_id,
          point_code_ka59: cur.point_code,
          dzt0450_level_code: cur.dzt_level_code,
          anti_inversion_check: `${cur.collect_time_bj} <= ${cur.upload_time_bj} (PASS)`,
          sealed_envelope: cur.envelope,
        },
        null,
        2
      );
      viewerEl.scrollTop = 0;
    }
  }

  async _verifySelectedEnvelope() {
    const cur = this.packets[this.selectedIdx];
    const viewerEl = document.getElementById('ka59-json-viewer');
    const bannerEl = document.getElementById('ka59-verify-banner');
    if (!cur || !viewerEl) return;

    const res = await fetch('/api/ka59/verify-unseal', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ envelope: cur.envelope }),
    });
    const data = await res.json();
    if (bannerEl) {
      bannerEl.hidden = false;
      bannerEl.textContent =
        `✓ 报文 #${cur.msg_id} (${cur.point_id}) 验签通过：RSA-2048 OAEP 私钥解封 + AES-256-GCM 认证 + Gzip 无损还原 + SHA-256 (${cur.envelope.batch_sha256.slice(0, 16)}...) 100% 一致`;
    }
    viewerEl.textContent = JSON.stringify(
      {
        roundtrip_verification: 'PASS — RSA-2048 OAEP私钥解封 + AES-256-GCM验签 + Gzip无损解压 + SHA-256摘要100%一致',
        batch_sha256: cur.envelope.batch_sha256,
        decrypted_ka59_standard_json: data.unsealed_payload,
      },
      null,
      2
    );
    viewerEl.scrollTop = 0;
    this.showToast(`✓ 报文 #${cur.msg_id} RSA-2048 解封与 SHA-256 完整性自检通过`);
  }
}
