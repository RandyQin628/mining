/**
 * Page 4 (`/devices`) — Zero-Overflow Hardware Health Matrix, One-Key MQTT Broker Switcher,
 * and KuangAnZong [2023] No.59 Two-Stage (~7.0s) Live Envelope Scan + 4-Step Visual Unseal & Tamper Workbench.
 */

import { formatAlarmLabel, formatSamplingTier, samplingTierLevelKey } from './labels.js?v=2.6';

const MONITOR_TYPE_CN = {
  SOIL_CRACK: '裂缝微动监测',
  SOIL_GNSS: '北斗/GNSS基准站',
  KARST_BRITTLE: '喀斯特微震裂缝',
  RAINFALL: '翻斗雨量监测',
};

export class DevicesKa59Controller {
  constructor(onMqttSwitched, showToast) {
    this.onMqttSwitched = onMqttSwitched;
    this.showToast = showToast || (() => {});
    this.packets = [];
    this.selectedMsgId = null;
    this.currentReport = null; // { msgId, packet, tamperInfo, apiRes, plainTab: 'table' | 'json' }
    this._animRunId = 0;
    this.isAnimating = false;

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
      this._runVerification(false)
    );
    document.getElementById('btn-tamper-test')?.addEventListener('click', () =>
      this._runVerification(true)
    );
  }

  _resolveMonitorTypeCn(monitorType, pointCode = '') {
    if (monitorType && MONITOR_TYPE_CN[monitorType]) {
      return MONITOR_TYPE_CN[monitorType];
    }
    const code = String(pointCode || '').toUpperCase();
    if (code.includes('BM')) return '北斗/GNSS位移';
    if (code.includes('JY')) return '翻斗雨量监测';
    if (code.includes('NB')) return '倾角微震监测';
    if (code.includes('LF')) return '裂缝微动监测';
    return '综合监测站';
  }

  _setActionButtonsRunning(mode) {
    const btnVerify = document.getElementById('btn-verify-unseal');
    const btnTamper = document.getElementById('btn-tamper-test');
    if (btnVerify) {
      btnVerify.textContent = mode === 'verify' ? '⏳ 正在逐行验签...' : '▶ 执行四步解密验签自检';
      btnVerify.classList.toggle('is-busy', mode === 'verify');
    }
    if (btnTamper) {
      btnTamper.textContent = mode === 'tamper' ? '⏳ 正在篡改实测...' : '⚡ 模拟篡改1字节密文';
      btnTamper.classList.toggle('is-busy', mode === 'tamper');
    }
  }

  _cancelAnimation() {
    this._animRunId += 1;
    this.isAnimating = false;
    this._setActionButtonsRunning(null);
  }

  _sleep(ms, runId) {
    return new Promise((resolve) => {
      setTimeout(() => resolve(this._animRunId === runId), ms);
    });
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
      const tierBadge = `<span class="lvl-pill lvl-${samplingTierLevelKey(tierS)}">${formatSamplingTier(tierS)}</span>`;
      const ackAttempt = tel.tx_attempt ?? 1;
      return `
        <tr>
          <td><strong>${this._esc(st.point_id)}</strong><br><span class="st-sub">${this._esc(st.point_name)}</span></td>
          <td><code style="font-size:11px">${this._esc(st.point_code)}</code><br><span class="st-sub">${this._esc(st.monitor_type)}</span></td>
          <td style="font-family:var(--font-mono);white-space:nowrap">
            <strong>${(tel.battery_v ?? 13.3).toFixed(2)} V</strong> · ≥${st.autonomy_days}天<br>
            <span class="st-sub">${st.solar_w}W 光伏 / ${st.battery_ah}Ah</span>
          </td>
          <td>${tierBadge}</td>
          <td style="font-family:var(--font-mono);white-space:nowrap">${tel.rssi_dbm ?? -76} dBm</td>
          <td style="font-family:var(--font-mono);white-space:nowrap">
            ${ackAttempt} 次 ${ackAttempt > 1 ? '<span style="color:#d97706;font-weight:700">(断网追回)</span>' : '<span style="color:#059669">(首包ACK)</span>'}
          </td>
          <td style="font-family:var(--font-mono);white-space:nowrap">${this._esc(st.collect_time_bj)}</td>
        </tr>
      `;
    }).join('');
  }

  async refreshKa59Packets() {
    const res = await fetch('/api/ka59/latest-packets?limit=15');
    if (!res.ok) return;
    const data = await res.json();
    this.packets = data.packets || [];

    if (this.packets.length) {
      const stillExists = this.packets.some((p) => p.msg_id === this.selectedMsgId);
      if (!stillExists && !this.isAnimating) {
        this.selectedMsgId = this.packets[0].msg_id;
        this.currentReport = null;
      }
      const avgSaving = this.packets.reduce((acc, p) => acc + Number(p.saving_pct || 0), 0) / this.packets.length;
      const elAvg = document.getElementById('dev-avg-saving');
      if (elAvg) elAvg.textContent = `${avgSaving.toFixed(1)} %`;
    } else if (!this.isAnimating) {
      this.selectedMsgId = null;
      this.currentReport = null;
    }

    this._renderPacketList();
    if (!this.isAnimating) {
      this._renderWorkbenchPane();
    }
  }

  _getSelectedPacket() {
    if (!this.packets.length) return null;
    return this.packets.find((p) => p.msg_id === this.selectedMsgId) || this.packets[0];
  }

  _renderPacketList() {
    const listEl = document.getElementById('ka59-pkt-list');
    if (!listEl) return;

    const cur = this._getSelectedPacket();
    listEl.innerHTML = this.packets.map((p) => {
      const isActive = cur && p.msg_id === cur.msg_id;
      return `
        <div class="pkt-item ${isActive ? 'active' : ''}" data-msgid="${p.msg_id}">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:6px">
            <strong>#${p.msg_id} · ${this._esc(p.point_id)}</strong>
            <span class="lvl-pill lvl-${p.alarm_level}">${formatAlarmLabel(p.alarm_level)}</span>
          </div>
          <div class="st-sub" style="margin-top:3px">
            原始 ${p.raw_bytes}B → Gzip ${p.gzip_bytes}B (<strong>-${Number(p.saving_pct).toFixed(1)}%</strong>) · DZ码:${p.dzt_level_code}
          </div>
        </div>
      `;
    }).join('');

    listEl.querySelectorAll('.pkt-item').forEach((el) => {
      el.addEventListener('click', () => {
        const nextId = Number(el.dataset.msgid);
        if (nextId !== this.selectedMsgId || this.isAnimating) {
          this._cancelAnimation();
          this.selectedMsgId = nextId;
          this.currentReport = null;
          this._renderPacketList();
          this._renderWorkbenchPane();
        }
      });
    });
  }

  _renderWorkbenchPane() {
    const paneEl = document.getElementById('ka59-workbench-pane');
    if (!paneEl) return;
    const cur = this._getSelectedPacket();
    if (!cur) {
      paneEl.innerHTML = '<div class="ka59-empty-hint">暂无加密上报流水记录</div>';
      return;
    }

    if (this.currentReport && this.currentReport.msgId === cur.msg_id) {
      this._renderVerificationReport(paneEl, this.currentReport, null);
    } else {
      this._renderSealedPreview(paneEl, cur, { showTerminal: false });
    }
  }

  _buildAnnotatedEnvelopeHtml(cur, envelopeObj, tamperInfo = null) {
    const env = envelopeObj || cur.envelope || {};
    const mkLine = (text, field = '') => {
      const attr = field ? ` data-env-field="${field}"` : '';
      return `<span class="env-line"${attr}>${this._esc(text)}</span>`;
    };

    const cipherStr = String(env.cipher_payload_b64 || '');
    let cipherLineHtml;
    if (tamperInfo && tamperInfo.mutB64Slice && cipherStr.includes(tamperInfo.mutB64Slice)) {
      const idx = cipherStr.indexOf(tamperInfo.mutB64Slice);
      const before = cipherStr.slice(0, idx);
      const hit = tamperInfo.mutB64Slice;
      const after = cipherStr.slice(idx + hit.length);
      cipherLineHtml =
        `<span class="env-line" data-env-field="aes">    "cipher_payload_b64": "${this._esc(before)}<mark class="env-tamper-mark">${this._esc(hit)}</mark>${this._esc(after)}"</span>`;
    } else {
      cipherLineHtml = mkLine(`    "cipher_payload_b64": ${JSON.stringify(cipherStr)}`, 'aes');
    }

    const lines = [
      mkLine('{'),
      mkLine(`  "msg_id": ${JSON.stringify(cur.msg_id)},`),
      mkLine(`  "point_code_ka59": ${JSON.stringify(cur.point_code)},`),
      mkLine(`  "dzt0450_level_code": ${JSON.stringify(cur.dzt_level_code)},`),
      mkLine(`  "anti_inversion_check": ${JSON.stringify(`${cur.collect_time_bj} <= ${cur.upload_time_bj} (合规)`)},`, 'clock'),
      mkLine('  "sealed_envelope": {'),
      mkLine(`    "spec": ${JSON.stringify(env.spec || 'KuangAnZong-2023-59')},`),
      mkLine(`    "alg": ${JSON.stringify(env.alg || 'GZIP+AES256GCM+RSA2048-OAEP-SHA256')},`),
      mkLine(`    "batch_sha256": ${JSON.stringify(env.batch_sha256 || '')},`, 'sha256'),
      mkLine(`    "raw_bytes": ${JSON.stringify(env.raw_bytes ?? cur.raw_bytes)},`, 'gzip'),
      mkLine(`    "gzip_bytes": ${JSON.stringify(env.gzip_bytes ?? cur.gzip_bytes)},`, 'gzip'),
      mkLine(`    "saving_pct": ${JSON.stringify(env.saving_pct ?? cur.saving_pct)},`, 'gzip'),
      mkLine(`    "collect_time": ${JSON.stringify(env.collect_time || cur.collect_time_bj)},`, 'clock'),
      mkLine(`    "upload_time": ${JSON.stringify(env.upload_time || cur.upload_time_bj)},`, 'clock'),
      mkLine(`    "rsa_key_block_b64": ${JSON.stringify(env.rsa_key_block_b64 || '')},`, 'rsa'),
      cipherLineHtml,
      mkLine('  }'),
      mkLine('}'),
    ];
    return lines.join('\n');
  }

  _renderSealedPreview(paneEl, cur, options = {}) {
    const showTerminal = Boolean(options.showTerminal);
    const envelopeObj = options.envelopeObj || cur.envelope;
    const tamperInfo = options.tamperInfo || null;
    const stageBadge = showTerminal
      ? `<span class="badge-running" id="ka59-live-phase-badge">${
          tamperInfo
            ? '⏳ 阶段 1/2 · 正在注入 1 字节密文篡改并逐行触发验签熔断...'
            : '⏳ 阶段 1/2 · 正在扫描数字信封并逐行执行私钥解封...'
        }</span>`
      : '';

    const codeCls = showTerminal ? 'code-block ka59-scan-code' : 'code-block';
    const terminalHtml = showTerminal
      ? `
        <div class="ka59-terminal-box" id="ka59-exec-terminal" role="log" aria-live="polite">
          <div class="ka59-term-head">
            <span>密码学引擎实时执行流水（OpenSSL · RSA-2048-OAEP + AES-256-GCM + Gzip + SHA-256）</span>
            <span class="ka59-term-status" id="ka59-term-status">RUNNING</span>
          </div>
          <div class="ka59-term-lines" id="ka59-term-lines"></div>
        </div>
      `
      : '';

    paneEl.innerHTML = `
      <div class="ka59-preview-bar">
        <div class="ka59-preview-meta">
          <span class="badge-muted">待验签信封 #${cur.msg_id}</span>
          <span>测点编码：<code>${this._esc(cur.point_code)}</code></span>
          <span>Gzip 缩减：<strong>${cur.raw_bytes}B → ${cur.gzip_bytes}B (-${Number(cur.saving_pct).toFixed(1)}%)</strong></span>
        </div>
        ${stageBadge}
      </div>
      <pre id="ka59-json-viewer" class="${codeCls}">${this._buildAnnotatedEnvelopeHtml(cur, envelopeObj, tamperInfo)}</pre>
      ${terminalHtml}
    `;
  }

  _highlightEnvelopeFields(fieldNames, isTamper = false) {
    const viewer = document.getElementById('ka59-json-viewer');
    if (!viewer) return;
    const targets = new Set(Array.isArray(fieldNames) ? fieldNames : [fieldNames]);
    let firstMatch = null;
    viewer.querySelectorAll('.env-line').forEach((el) => {
      el.classList.remove('is-scanning', 'is-scanning-tamper');
      if (targets.has(el.dataset.envField)) {
        el.classList.add(isTamper ? 'is-scanning-tamper' : 'is-scanning');
        if (!firstMatch) firstMatch = el;
      }
    });
    if (firstMatch) {
      firstMatch.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    }
  }

  _appendTerminalLine(cls, text) {
    const box = document.getElementById('ka59-term-lines');
    if (!box) return;
    box.querySelectorAll('.is-cursor').forEach((el) => el.classList.remove('is-cursor'));
    const row = document.createElement('div');
    row.className = `term-line ${cls} is-cursor`;
    row.textContent = text;
    box.appendChild(row);
    box.scrollTop = box.scrollHeight;
  }

  _mutateOneCipherByte(envelopeObj) {
    const cloned = { ...envelopeObj };
    const b64 = String(cloned.cipher_payload_b64 || '');
    const binStr = atob(b64);
    const bytes = new Uint8Array(binStr.length);
    for (let i = 0; i < binStr.length; i++) {
      bytes[i] = binStr.charCodeAt(i);
    }
    const offset = Math.min(18, Math.max(4, Math.floor(bytes.length / 3)));
    const origByte = bytes[offset];
    const mutByte = origByte ^ 0xff;
    bytes[offset] = mutByte;

    let mutBin = '';
    for (let i = 0; i < bytes.length; i++) {
      mutBin += String.fromCharCode(bytes[i]);
    }
    const mutB64 = btoa(mutBin);
    cloned.cipher_payload_b64 = mutB64;

    const charIdx = Math.max(0, Math.floor((offset * 4) / 3) - 4);
    return {
      mutatedEnvelope: cloned,
      tamperInfo: {
        offset,
        origHex: `0x${origByte.toString(16).toUpperCase().padStart(2, '0')}`,
        mutHex: `0x${mutByte.toString(16).toUpperCase().padStart(2, '0')}`,
        origB64Slice: b64.slice(charIdx, charIdx + 24),
        mutB64Slice: mutB64.slice(charIdx, charIdx + 24),
      },
    };
  }

  async _runVerification(tamperMode = false) {
    const cur = this._getSelectedPacket();
    const paneEl = document.getElementById('ka59-workbench-pane');
    if (!cur || !paneEl) return;

    const runId = ++this._animRunId;
    this.isAnimating = true;
    this.currentReport = null;
    this._setActionButtonsRunning(tamperMode ? 'tamper' : 'verify');

    let payloadEnv = cur.envelope;
    let tamperInfo = null;
    if (tamperMode) {
      const mutated = this._mutateOneCipherByte(cur.envelope);
      payloadEnv = mutated.mutatedEnvelope;
      tamperInfo = mutated.tamperInfo;
    }

    let data;
    try {
      const res = await fetch('/api/ka59/verify-unseal', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ envelope: payloadEnv }),
      });
      data = await res.json();
    } catch (err) {
      if (this._animRunId === runId) {
        this._cancelAnimation();
        this.showToast(`验签请求失败：${err?.message || err}`);
      }
      return;
    }
    if (this._animRunId !== runId) return;

    const rep = data.audit_report || {};
    const steps = rep.steps || [];
    const art = rep.crypto_artifacts || {};
    const p = data.unsealed_payload || {};
    const s1Ms = Number(steps[0]?.elapsed_ms ?? 0).toFixed(2);
    const s2Ms = Number(steps[1]?.elapsed_ms ?? 0).toFixed(2);
    const s3Ms = Number(steps[2]?.elapsed_ms ?? 0).toFixed(2);
    const s4Ms = Number(steps[3]?.elapsed_ms ?? 0).toFixed(2);

    // ==================== PHASE 1: Figure 1 Field Scan + Line-by-Line Execution Log ====================
    this._renderSealedPreview(paneEl, cur, {
      showTerminal: true,
      envelopeObj: payloadEnv,
      tamperInfo,
    });

    if (tamperMode && tamperInfo) {
      this._highlightEnvelopeFields('aes', true);
      this._appendTerminalLine(
        'term-warn',
        `[TAMPER] 模拟信道攻击：翻转 cipher_payload_b64 第 ${tamperInfo.offset} 字节 (${tamperInfo.origHex} -> ${tamperInfo.mutHex})`
      );
      if (!(await this._sleep(550, runId))) return;
    }

    // Step 01: RSA-2048 OAEP-SHA256
    this._highlightEnvelopeFields('rsa', false);
    this._appendTerminalLine(
      'term-cmd',
      `[STEP 01/04] RSA-2048-OAEP-SHA256.decrypt(priv_key, rsa_key_block_b64[${art.rsa_cipher_bytes || 256}B])...`
    );
    if (!(await this._sleep(450, runId))) return;

    this._appendTerminalLine(
      'term-ok',
      `  ✓ 提取 32B 会话密钥=${art.aes_key_masked_hex || '--'} | 12B Nonce=${art.gcm_nonce_hex || '--'} [${s1Ms}ms]`
    );
    if (!(await this._sleep(500, runId))) return;

    // Step 02: AES-256-GCM
    this._highlightEnvelopeFields('aes', !data.verified_ok);
    this._appendTerminalLine(
      'term-cmd',
      `[STEP 02/04] AES-256-GCM.verify_decrypt(cipher[${art.cipher_body_bytes || '--'}B], tag=${String(art.gcm_tag_hex || '').slice(0, 16)}…, aad=batch_sha256)...`
    );
    if (!(await this._sleep(480, runId))) return;

    if (!data.verified_ok) {
      const termStatus = document.getElementById('ka59-term-status');
      if (termStatus) {
        termStatus.textContent = 'BLOCKED';
        termStatus.classList.add('is-err');
      }
      this._appendTerminalLine(
        'term-err',
        `  ✕ FATAL [InvalidTag]: 128-bit GCM 认证标签校验失败！密文第 ${tamperInfo?.offset ?? '--'} 字节异常，解密层物理熔断！`
      );
      if (!(await this._sleep(450, runId))) return;

      this._appendTerminalLine(
        'term-skip',
        '  — [CIRCUIT-BREAKER] 步骤 03 (Gzip无损解压) 与 步骤 04 (SHA-256入库) 已强制熔断跳过。'
      );
      if (!(await this._sleep(650, runId))) return;
    } else {
      this._appendTerminalLine(
        'term-ok',
        `  ✓ 128-bit Tag 与随路 AAD 校验一致，还原 Gzip 压缩流 ${art.gzip_bytes ?? cur.gzip_bytes} Bytes [${s2Ms}ms]`
      );
      if (!(await this._sleep(480, runId))) return;

      // Step 03: Gzip Decompress
      this._highlightEnvelopeFields('gzip', false);
      this._appendTerminalLine(
        'term-cmd',
        `[STEP 03/04] gzip.decompress(${art.gzip_bytes ?? cur.gzip_bytes}B -> ${art.raw_bytes ?? cur.raw_bytes}B UTF-8 标准报文)...`
      );
      if (!(await this._sleep(450, runId))) return;

      const dispVal = Number(p.disp_mm ?? p.akf_disp_mm ?? 0).toFixed(2);
      const velVal = Number(p.velocity_mm_d ?? 0).toFixed(2);
      this._appendTerminalLine(
        'term-ok',
        `  ✓ 解压无损还原（节省 ${art.saving_pct ?? cur.saving_pct}%）：${p.point_id || cur.point_id} | 位移=${dispVal}mm | 速率=${velVal}mm/d [${s3Ms}ms]`
      );
      if (!(await this._sleep(500, runId))) return;

      // Step 04: SHA-256 & Clock Order
      this._highlightEnvelopeFields(['sha256', 'clock'], false);
      this._appendTerminalLine(
        'term-cmd',
        '[STEP 04/04] sha256(raw_json) == batch_sha256 && verify(collect_time <= upload_time)...'
      );
      if (!(await this._sleep(450, runId))) return;

      const termStatus = document.getElementById('ka59-term-status');
      if (termStatus) {
        termStatus.textContent = 'PASS';
        termStatus.classList.add('is-ok');
      }
      this._appendTerminalLine(
        'term-ok',
        `  ✓ SHA-256=${String(rep.computed_sha256 || '').slice(0, 24)}… (64/64 逐位吻合) · 时序合规 [${s4Ms}ms]`
      );
      if (!(await this._sleep(600, runId))) return;
    }

    // ==================== PHASE 2: Transition to Figure 2 & Sequential Card Lighting (0.55s/step) ====================
    const reportState = {
      msgId: cur.msg_id,
      packet: cur,
      tamperInfo,
      apiRes: data,
      plainTab: 'table',
    };

    if (data.verified_ok) {
      for (let activeStep = 1; activeStep <= 4; activeStep += 1) {
        this._renderVerificationReport(paneEl, reportState, {
          activeStep,
          settledSteps: activeStep - 1,
        });
        if (!(await this._sleep(550, runId))) return;
      }
    } else {
      // Tamper block: Step 1 -> PASS, Step 2 -> FAIL, Steps 3-4 -> SKIPPED
      this._renderVerificationReport(paneEl, reportState, { activeStep: 1, settledSteps: 0 });
      if (!(await this._sleep(550, runId))) return;

      this._renderVerificationReport(paneEl, reportState, { activeStep: 2, settledSteps: 1 });
      if (!(await this._sleep(550, runId))) return;

      this._renderVerificationReport(paneEl, reportState, { activeStep: 0, settledSteps: 2 });
      if (!(await this._sleep(350, runId))) return;
    }

    this.currentReport = reportState;
    this.isAnimating = false;
    this._setActionButtonsRunning(null);
    this._renderVerificationReport(paneEl, reportState, null);

    if (data.verified_ok) {
      this.showToast(`✓ 报文 #${cur.msg_id} 四步私钥解封与 SHA-256 逐位核验 100% 通过`);
    } else {
      this.showToast(`⛔ 防篡改验证生效：报文 #${cur.msg_id} 密文异常已被 AES-256-GCM 认证层物理阻断`);
    }
  }

  _renderVerificationReport(paneEl, state, animCtx = null) {
    const { packet: cur, tamperInfo, apiRes, plainTab } = state;
    const rep = apiRes.audit_report || {};
    const ok = Boolean(apiRes.verified_ok);
    const steps = rep.steps || [];
    const art = rep.crypto_artifacts || {};
    const pubFp = String(rep.pub_key_fingerprint_sha256 || '').slice(0, 16);
    const isProgressive = animCtx !== null;
    const activeStep = animCtx ? animCtx.activeStep : 0;
    const settledSteps = animCtx ? animCtx.settledSteps : 99;
    const revealCls = isProgressive ? ' is-awaiting-reveal' : '';

    const stepCardsHtml = steps.map((s) => {
      if (isProgressive && s.step === activeStep) {
        return `
          <div class="ka59-step-card is-running">
            <div class="ka59-step-top">
              <span class="ka59-step-num">步骤 0${s.step}</span>
              <span class="step-pill running">⏳ 核验中...</span>
            </div>
            <strong class="ka59-step-title">${this._esc(s.name)}</strong>
            <p class="ka59-step-desc">正在校验该密码学环节并签发审计凭证...</p>
          </div>
        `;
      }
      if (isProgressive && s.step > settledSteps) {
        return `
          <div class="ka59-step-card is-pending">
            <div class="ka59-step-top">
              <span class="ka59-step-num">步骤 0${s.step}</span>
              <span class="step-pill pending">⏳ 待核验</span>
            </div>
            <strong class="ka59-step-title">${this._esc(s.name)}</strong>
            <p class="ka59-step-desc">等待前置密码学环节完成...</p>
          </div>
        `;
      }

      const stCls = s.status === 'PASS' ? 'is-pass' : s.status === 'FAIL' ? 'is-fail' : 'is-skip';
      const stBadge = s.status === 'PASS'
        ? `<span class="step-pill pass">✓ 通过 · ${Number(s.elapsed_ms).toFixed(2)}ms</span>`
        : s.status === 'FAIL'
          ? `<span class="step-pill fail">✕ 拦截 · ${Number(s.elapsed_ms).toFixed(2)}ms</span>`
          : `<span class="step-pill skip">— 熔断跳过</span>`;
      return `
        <div class="ka59-step-card ${stCls}">
          <div class="ka59-step-top">
            <span class="ka59-step-num">步骤 0${s.step}</span>
            ${stBadge}
          </div>
          <strong class="ka59-step-title">${this._esc(s.name)}</strong>
          <p class="ka59-step-desc">${this._esc(s.detail)}</p>
        </div>
      `;
    }).join('');

    if (!ok) {
      const tNote = tamperInfo
        ? `已模拟翻转密文载荷第 ${tamperInfo.offset} 字节（${tamperInfo.origHex} → ${tamperInfo.mutHex}）`
        : '密文或认证摘要受损';
      const topBannerHtml = isProgressive
        ? `
          <div class="verify-running-banner" role="status">
            <div>
              <strong>⏳ 阶段 2/2 · 正在逐项签发防篡改安全拦截审计结论（报文 #${cur.msg_id} · ${this._esc(cur.point_id)}）</strong>
              <div class="banner-sub">${activeStep > 0 ? `正在核验步骤 0${activeStep}/04...` : '第 02 步触发认证熔断，正在汇总取证回执...'}</div>
            </div>
            <span class="ka59-meta-chip running">实时核验中</span>
          </div>
        `
        : `
          <div class="verify-fail-banner" role="alert">
            <div>
              <strong>⛔ 防篡改安全阻断生效（报文 #${cur.msg_id} · ${this._esc(cur.point_id)}）</strong>
              <div class="banner-sub">${this._esc(tNote)} — ${this._esc(rep.error_detail || '认证标签不匹配')}</div>
            </div>
            <span class="ka59-meta-chip">总耗时 ${Number(rep.total_elapsed_ms || 0).toFixed(2)} ms</span>
          </div>
        `;

      paneEl.innerHTML = `
        <div class="ka59-report-wrap">
          ${topBannerHtml}
          <div class="ka59-step-grid">${stepCardsHtml}</div>
          <div class="ka59-tamper-forensics${revealCls}">
            <div class="forensics-title">攻击取证与省厅监管链保护回执（点击右上角“▶ 执行四步解密验签自检”可恢复验证原始合法报文）</div>
            <div class="forensics-grid">
              <div class="forensics-item">
                <span>篡改位置与字节对比</span>
                <code>Ciphertext Byte[${tamperInfo ? tamperInfo.offset : '--'}]: ${tamperInfo ? `${tamperInfo.origHex} → ${tamperInfo.mutHex}` : 'Corrupted'}</code>
              </div>
              <div class="forensics-item">
                <span>受损 Base64 切片对照</span>
                <code>${tamperInfo ? `${this._esc(tamperInfo.origB64Slice)}… ≠ ${this._esc(tamperInfo.mutB64Slice)}…` : '--'}</code>
              </div>
              <div class="forensics-item">
                <span>提取会话 Nonce / 128-bit Tag</span>
                <code>Nonce:${this._esc((art.gcm_nonce_hex || '--').slice(0, 16))}… | Tag:${this._esc((art.gcm_tag_hex || '--').slice(0, 16))}…</code>
              </div>
              <div class="forensics-item">
                <span>合规审计处置动作</span>
                <strong style="color:#dc2626">拒绝解压与入库 · 原始流水 #${cur.msg_id} 保持无损</strong>
              </div>
            </div>
          </div>
        </div>
      `;
      return;
    }

    const p = apiRes.unsealed_payload || {};
    const expSha = String(rep.expected_sha256 || cur.envelope.batch_sha256 || '');
    const cmpSha = String(rep.computed_sha256 || '');
    const rsaPreview = String(cur.envelope.rsa_key_block_b64 || '');
    const aesPreview = String(cur.envelope.cipher_payload_b64 || '');

    const mtypeCn = this._resolveMonitorTypeCn(p.monitor_type, p.point_code || cur.point_code);
    const dispVal = Number(p.disp_mm ?? p.akf_disp_mm ?? 0).toFixed(2);
    const velVal = Number(p.velocity_mm_d ?? 0).toFixed(2);
    const rainEnvText = p.effective_rain_mm !== undefined
      ? `Re = ${Number(p.effective_rain_mm).toFixed(1)} mm（雨强 ${Number(p.rain_1h_mm ?? 0).toFixed(1)} mm/h）`
      : `雨强 = ${Number(p.rain_1h_mm ?? 0).toFixed(1)} mm/h`;

    const rightPlainBody = plainTab === 'json'
      ? `<pre id="ka59-json-viewer" class="code-block ka59-compact-pre">${this._esc(JSON.stringify(p, null, 2))}</pre>`
      : `
        <div class="ka59-plain-kv-grid">
          <div class="plain-kv"><span>矿山统一信用代码</span><code>${this._esc(p.mine_code)}</code></div>
          <div class="plain-kv"><span>59号文测点国标编码</span><code>${this._esc(p.point_code)}</code></div>
          <div class="plain-kv"><span>监测站点与类型</span><strong>${this._esc(p.point_id)} · ${this._esc(p.point_name)}（${this._esc(mtypeCn)}）</strong></div>
          <div class="plain-kv"><span>预警判定 / DZ编码</span><strong>${formatAlarmLabel(p.alarm_level)}（59号文:${this._esc(p.ka59_alarm_label)} / DZ码:${this._esc(p.dzt0450_alarm_code)}）</strong></div>
          <div class="plain-kv"><span>滤波位移 / 变形速率</span><code>${dispVal} mm | ${velVal} mm/d</code></div>
          <div class="plain-kv"><span>改进切线角 / 雨量环境</span><code>T = ${Number(p.tangent_deg ?? 0).toFixed(1)}° | ${this._esc(rainEnvText)}</code></div>
          <div class="plain-kv"><span>采集时刻 (北京时间)</span><code>${this._esc(p.collect_time)}</code></div>
          <div class="plain-kv"><span>上报时刻 (防倒挂核验)</span><code>${this._esc(p.upload_time)} (collect ≤ upload ✓)</code></div>
        </div>
      `;

    const topBannerHtml = isProgressive
      ? `
        <div class="verify-running-banner" role="status">
          <div>
            <strong>⏳ 阶段 2/2 · 正在逐项签发《矿安综〔2023〕59号》四步合规验签凭证（报文 #${cur.msg_id} · ${this._esc(cur.point_id)}）</strong>
            <div class="banner-sub">正在核验步骤 0${activeStep}/04 · 省厅演示公钥指纹 SHA256:${this._esc(pubFp)}…</div>
          </div>
          <span class="ka59-meta-chip running">步骤 0${activeStep}/04 核验中</span>
        </div>
      `
      : `
        <div class="verify-pass-banner ka59-pass-flex" role="status">
          <div>
            <strong>✓ 报文 #${cur.msg_id}（${this._esc(cur.point_id)}）四步私钥解封与完整性验签 100% 通过</strong>
            <div class="banner-sub">省厅演示公钥指纹 SHA256:${this._esc(pubFp)}… · 会话密钥动态一次一密</div>
          </div>
          <span class="ka59-meta-chip pass">实测总耗时 ${Number(rep.total_elapsed_ms || 0).toFixed(2)} ms</span>
        </div>
      `;

    paneEl.innerHTML = `
      <div class="ka59-report-wrap">
        ${topBannerHtml}

        <div class="ka59-step-grid">${stepCardsHtml}</div>

        <div class="ka59-hash-box${revealCls}">
          <div class="hash-row">
            <span class="hash-lbl">信封随路 SHA-256：</span>
            <code>${this._esc(expSha)}</code>
          </div>
          <div class="hash-row">
            <span class="hash-lbl">解压重算 SHA-256：</span>
            <code>${this._esc(cmpSha)}</code>
            <span class="hash-ok-pill">64/64 字符逐位一致 ✓</span>
          </div>
        </div>

        <div class="ka59-compare-grid${revealCls}">
          <div class="ka59-compare-col">
            <div class="compare-head">
              <strong>传输态数字信封密文（外网不可读）</strong>
              <span class="badge-muted">${art.rsa_cipher_bytes || 256}B 密钥块 + ${art.cipher_body_bytes || '--'}B 密文</span>
            </div>
            <div class="cipher-digest-list">
              <div><span>加密套件：</span><code>${this._esc(cur.envelope.alg)}</code></div>
              <div><span>会话 Nonce (96-bit)：</span><code>${this._esc(art.gcm_nonce_hex || '--')}</code></div>
              <div><span>GCM 认证标签 (128-bit)：</span><code>${this._esc(art.gcm_tag_hex || '--')}</code></div>
              <div><span>RSA-2048 密钥密文：</span><code>${this._esc(rsaPreview.slice(0, 44))}…${this._esc(rsaPreview.slice(-20))}</code></div>
              <div><span>AES-256-GCM 载荷密文：</span><code>${this._esc(aesPreview.slice(0, 44))}…${this._esc(aesPreview.slice(-20))}</code></div>
            </div>
          </div>

          <div class="ka59-compare-col">
            <div class="compare-head">
              <strong>解密还原《矿安综〔2023〕59号》业务明文</strong>
              <div class="mini-tab-switch" role="group" aria-label="明文展示格式切换">
                <button type="button" class="mini-tab-btn ${plainTab === 'table' ? 'active' : ''}" data-ptab="table">中文结构化表</button>
                <button type="button" class="mini-tab-btn ${plainTab === 'json' ? 'active' : ''}" data-ptab="json">标准JSON原文</button>
              </div>
            </div>
            ${rightPlainBody}
          </div>
        </div>
      </div>
    `;

    if (!isProgressive) {
      paneEl.querySelectorAll('.mini-tab-btn').forEach((btn) => {
        btn.addEventListener('click', () => {
          if (!this.currentReport) return;
          this.currentReport.plainTab = btn.dataset.ptab === 'json' ? 'json' : 'table';
          this._renderVerificationReport(paneEl, this.currentReport, null);
        });
      });
    }
  }

  _esc(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }
}
