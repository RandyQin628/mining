"""
KuangAnZong [2023] No.59 + DZ/T 0450-2023 Dual-Standard Codec & Crypto Pipeline
===============================================================================
Implements:
  1. 18-digit Unified Social Credit Code + Slope Partition (`01` Open-Pit / `02` Waste Dump) point coder
  2. Anti-clock-inversion timestamp sanitizer (`collect_epoch <= upload_epoch`)
  3. Lossless `Gzip` compression + `RSA-2048 OAEP (SHA-256)` + `AES-256-GCM` digital envelope
     (plus round-trip decryption & SHA-256 integrity verification for live audit inspection)
  4. `DZ/T 0450-2023` downlink `$cmd=setsensortime` & `$cmd=broadcast` builders and level mapping
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

CST_TZ = timezone(timedelta(hours=8))

# DZ/T 0450-2023 Section 8.6.15 exact warning level codes (0=Red .. 3=Blue, 4=Normal)
ALARM_TO_DZT0450_CODE: Dict[str, int] = {
    "RED": 0,
    "ORANGE": 1,
    "YELLOW": 2,
    "BLUE": 3,
    "NORMAL": 4,
}
DZT0450_CODE_TO_ALARM: Dict[int, str] = {v: k for k, v in ALARM_TO_DZT0450_CODE.items()}

# KuangAn-59 Roman numeral / standard level mapping
ALARM_TO_KA59_CODE: Dict[str, str] = {
    "RED": "I级(红)",
    "ORANGE": "II级(橙)",
    "YELLOW": "III级(黄)",
    "BLUE": "IV级(蓝)",
    "NORMAL": "正常",
}


def format_beijing_time(epoch_s: float) -> str:
    return datetime.fromtimestamp(epoch_s, tz=CST_TZ).strftime("%Y-%m-%d %H:%M:%S")


def build_ka59_codes(
    mine_credit_code: str,
    partition_code: str,
    slope_seq: int,
    sensor_type_code: str,
    point_seq: int,
) -> Tuple[str, str]:
    """
    Generate standard `slope_code` and `point_code` per KuangAnZong [2023] No.59.
    - `partition_code`: '01' (open-pit slope) or '02' (waste dump / mapped industrial plaza slope)
    - `sensor_type_code`: 'LF' (crack), 'BM' (GNSS surface disp), 'JY' (rainfall), 'NB' (tilt/micro-seismic)
    """
    p_code = partition_code if partition_code in ("01", "02") else "02"
    slope_code = f"{mine_credit_code}{p_code}{slope_seq:02d}"
    point_code = f"{slope_code}{sensor_type_code}{point_seq:03d}"
    return slope_code, point_code


def build_dzt0450_setsensortime_cmd(
    sensor_id: str,
    sample_intv_s: int,
    upload_intv_s: int,
    plus_intv_s: int,
    msgid: int = 101,
) -> str:
    return (
        f"$cmd=setsensortime&sensor_id={sensor_id}"
        f"&sample_intv={sample_intv_s}&upload_intv={upload_intv_s}"
        f"&plus_intv={plus_intv_s}&msgid={msgid};"
    )


def build_dzt0450_broadcast_cmd(evac_text: str, repeat_num: int = 3, msgid: int = 202) -> str:
    gb_len = len(evac_text.encode("gb18030", errors="replace"))
    return f"$cmd=broadcast&b_num={repeat_num}&b_size={gb_len}&b_content={evac_text}&msgid={msgid};"


@dataclass
class SealedKa59Envelope:
    batch_sha256: str
    raw_json_str: str
    raw_bytes_len: int
    gzip_bytes_len: int
    compression_saving_pct: float
    rsa_encrypted_key_b64: str
    aes_gcm_cipher_b64: str
    collect_time_bj: str
    upload_time_bj: str

    def to_envelope_dict(self) -> Dict[str, object]:
        return {
            "spec": "KuangAnZong-2023-59",
            "alg": "GZIP+AES256GCM+RSA2048-OAEP-SHA256",
            "batch_sha256": self.batch_sha256,
            "raw_bytes": self.raw_bytes_len,
            "gzip_bytes": self.gzip_bytes_len,
            "saving_pct": round(self.compression_saving_pct, 1),
            "collect_time": self.collect_time_bj,
            "upload_time": self.upload_time_bj,
            "rsa_key_block_b64": self.rsa_encrypted_key_b64,
            "cipher_payload_b64": self.aes_gcm_cipher_b64,
        }


class Ka59CryptoPipeline:
    """Manages RSA-2048 keypair and executes Gzip + RSA-2048 digital envelope sealing/unsealing."""

    def __init__(self, key_dir: Path | None = None) -> None:
        base_dir = key_dir or (Path(__file__).resolve().parent / "keys")
        base_dir.mkdir(parents=True, exist_ok=True)
        priv_path = base_dir / "demo_provincial_rsa2048_priv.pem"
        pub_path = base_dir / "demo_provincial_rsa2048_pub.pem"

        if priv_path.exists() and pub_path.exists():
            self._priv_key = serialization.load_pem_private_key(priv_path.read_bytes(), password=None)
            self._pub_key = serialization.load_pem_public_key(pub_path.read_bytes())
        else:
            self._priv_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            self._pub_key = self._priv_key.public_key()
            priv_path.write_bytes(
                self._priv_key.private_bytes(
                    encoding=serialization.Encoding.PEM,
                    format=serialization.PrivateFormat.PKCS8,
                    encryption_algorithm=serialization.NoEncryption(),
                )
            )
            pub_path.write_bytes(
                self._pub_key.public_bytes(
                    encoding=serialization.Encoding.PEM,
                    format=serialization.PublicFormat.SubjectPublicKeyInfo,
                )
            )

        pub_der = self._pub_key.public_bytes(
            encoding=serialization.Encoding.DER,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        self.pub_key_fingerprint_sha256: str = hashlib.sha256(pub_der).hexdigest()

    def seal_ka59_payload(self, payload: Dict[str, object]) -> SealedKa59Envelope:
        # Enforce strict anti-clock-inversion rule (`collect_epoch <= upload_epoch`)
        c_ep = float(payload.get("collect_epoch", 0.0))
        u_ep = float(payload.get("upload_epoch", c_ep))
        if u_ep < c_ep:
            u_ep = c_ep

        enriched = dict(payload)
        enriched["collect_time"] = format_beijing_time(c_ep)
        enriched["upload_time"] = format_beijing_time(u_ep)

        alarm_str = str(enriched.get("alarm_level", "NORMAL"))
        enriched["ka59_alarm_label"] = ALARM_TO_KA59_CODE.get(alarm_str, "正常")
        enriched["dzt0450_alarm_code"] = ALARM_TO_DZT0450_CODE.get(alarm_str, 4)

        raw_json_str = json.dumps(enriched, ensure_ascii=False, separators=(",", ":"))
        raw_bytes = raw_json_str.encode("utf-8")
        batch_sha256 = hashlib.sha256(raw_bytes).hexdigest()

        # 1. Lossless Gzip stream compression
        gzip_bytes = gzip.compress(raw_bytes, compresslevel=6)

        # 2. Ephemeral AES-256-GCM data encryption + RSA-2048 OAEP digital envelope over (key || nonce)
        aes_key = os.urandom(32)
        nonce = os.urandom(12)
        aes_cipher = AESGCM(aes_key).encrypt(nonce, gzip_bytes, batch_sha256.encode("ascii"))

        key_bundle = aes_key + nonce  # 44 bytes -> well within 2048-bit RSA OAEP-SHA256 190-byte limit
        rsa_block = self._pub_key.encrypt(
            key_bundle,
            padding.OAEP(
                mgf=padding.MGF1(algorithm=hashes.SHA256()),
                algorithm=hashes.SHA256(),
                label=None,
            ),
        )

        saving_pct = (1.0 - (len(gzip_bytes) / max(1, len(raw_bytes)))) * 100.0
        return SealedKa59Envelope(
            batch_sha256=batch_sha256,
            raw_json_str=raw_json_str,
            raw_bytes_len=len(raw_bytes),
            gzip_bytes_len=len(gzip_bytes),
            compression_saving_pct=saving_pct,
            rsa_encrypted_key_b64=base64.b64encode(rsa_block).decode("ascii"),
            aes_gcm_cipher_b64=base64.b64encode(aes_cipher).decode("ascii"),
            collect_time_bj=enriched["collect_time"],
            upload_time_bj=enriched["upload_time"],
        )

    def unseal_ka59_envelope(self, env_dict: Dict[str, object]) -> Dict[str, object]:
        report = self.inspect_and_unseal_ka59_envelope(env_dict)
        if not report["verified_ok"] or report["unsealed_payload"] is None:
            raise ValueError(str(report.get("error_detail") or "Unseal verification failed"))
        return report["unsealed_payload"]

    def inspect_and_unseal_ka59_envelope(self, env_dict: Dict[str, object]) -> Dict[str, object]:
        """
        Executes 4-stage cryptographic unsealing with real timing & intermediate forensic evidence.
        Captures exact failure stage if RSA key block, AES-GCM ciphertext/AAD, Gzip stream, or SHA-256 is tampered.
        """
        t_start = time.perf_counter()
        expected_sha = str(env_dict.get("batch_sha256", ""))
        steps: List[Dict[str, object]] = [
            {"step": 1, "name": "RSA-2048 OAEP 私钥解封", "status": "SKIPPED", "elapsed_ms": 0.0, "detail": "未执行"},
            {"step": 2, "name": "AES-256-GCM 认证解密", "status": "SKIPPED", "elapsed_ms": 0.0, "detail": "已熔断跳过"},
            {"step": 3, "name": "Gzip 字节流无损解压", "status": "SKIPPED", "elapsed_ms": 0.0, "detail": "已熔断跳过"},
            {"step": 4, "name": "SHA-256 摘要与时序核验", "status": "SKIPPED", "elapsed_ms": 0.0, "detail": "已熔断跳过"},
        ]

        # Stage 1: RSA-2048 OAEP-SHA256 key unsealing
        t0 = time.perf_counter()
        try:
            rsa_block = base64.b64decode(str(env_dict.get("rsa_key_block_b64", "")), validate=True)
            key_bundle = self._priv_key.decrypt(
                rsa_block,
                padding.OAEP(
                    mgf=padding.MGF1(algorithm=hashes.SHA256()),
                    algorithm=hashes.SHA256(),
                    label=None,
                ),
            )
            if len(key_bundle) != 44:
                raise ValueError(f"Unexpected session key bundle length {len(key_bundle)}B")
            aes_key, nonce = key_bundle[:32], key_bundle[32:44]
            s1_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            aes_masked = f"{aes_key[:4].hex()}…{aes_key[-4:].hex()}"
            nonce_hex = nonce.hex()
            steps[0] = {
                "step": 1,
                "name": "RSA-2048 OAEP 私钥解封",
                "status": "PASS",
                "elapsed_ms": s1_ms,
                "detail": f"{len(rsa_block)}B 密文块 → 提取 32B 会话密钥 ({aes_masked}) + 12B Nonce ({nonce_hex[:12]}…)",
            }
        except Exception as exc:
            s1_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            steps[0] = {
                "step": 1,
                "name": "RSA-2048 OAEP 私钥解封",
                "status": "FAIL",
                "elapsed_ms": s1_ms,
                "detail": "RSA-2048 OAEP 数字信封密钥块解封失败，拒绝后续操作",
            }
            return {
                "verified_ok": False,
                "sha256_matched": False,
                "failed_stage": 1,
                "error_code": "RSA_OAEP_DECRYPT_FAILED",
                "error_detail": f"第 ① 步 RSA-2048 OAEP 私钥解封失败：{exc}",
                "total_elapsed_ms": round((time.perf_counter() - t_start) * 1000.0, 3),
                "pub_key_fingerprint_sha256": self.pub_key_fingerprint_sha256,
                "expected_sha256": expected_sha,
                "computed_sha256": None,
                "steps": steps,
                "crypto_artifacts": {},
                "unsealed_payload": None,
            }

        # Stage 2: AES-256-GCM authenticated decryption (verifies 128-bit GCM Tag + AAD batch_sha256)
        t1 = time.perf_counter()
        gcm_tag_hex = ""
        cipher_body_len = 0
        try:
            aes_cipher = base64.b64decode(str(env_dict.get("cipher_payload_b64", "")), validate=True)
            if len(aes_cipher) < 17:
                raise ValueError("AES-GCM payload shorter than 16B authentication tag")
            gcm_tag_hex = aes_cipher[-16:].hex()
            cipher_body_len = len(aes_cipher) - 16
            gzip_bytes = AESGCM(aes_key).decrypt(nonce, aes_cipher, expected_sha.encode("ascii"))
            s2_ms = round((time.perf_counter() - t1) * 1000.0, 3)
            steps[1] = {
                "step": 2,
                "name": "AES-256-GCM 认证解密",
                "status": "PASS",
                "elapsed_ms": s2_ms,
                "detail": f"128-bit Tag ({gcm_tag_hex[:16]}…) 与随路 AAD 校验通过，解密 {cipher_body_len}B 载荷",
            }
        except InvalidTag:
            s2_ms = round((time.perf_counter() - t1) * 1000.0, 3)
            steps[1] = {
                "step": 2,
                "name": "AES-256-GCM 认证解密",
                "status": "FAIL",
                "elapsed_ms": s2_ms,
                "detail": f"128-bit 认证标签 ({gcm_tag_hex[:16] or 'N/A'}…) 校验不匹配 (InvalidTag)，物理阻断！",
            }
            return {
                "verified_ok": False,
                "sha256_matched": False,
                "failed_stage": 2,
                "error_code": "AES_GCM_AUTH_TAG_MISMATCH",
                "error_detail": "检测到密文载荷或随路摘要被篡改！AES-256-GCM 128-bit 认证标签校验失败（InvalidTag），已在解密层物理熔断拦截，拒绝解压与入库。",
                "total_elapsed_ms": round((time.perf_counter() - t_start) * 1000.0, 3),
                "pub_key_fingerprint_sha256": self.pub_key_fingerprint_sha256,
                "expected_sha256": expected_sha,
                "computed_sha256": None,
                "steps": steps,
                "crypto_artifacts": {
                    "rsa_cipher_bytes": len(rsa_block),
                    "aes_key_masked_hex": aes_masked,
                    "gcm_nonce_hex": nonce_hex,
                    "gcm_tag_hex": gcm_tag_hex,
                    "cipher_body_bytes": cipher_body_len,
                },
                "unsealed_payload": None,
            }
        except Exception as exc:
            s2_ms = round((time.perf_counter() - t1) * 1000.0, 3)
            steps[1] = {
                "step": 2,
                "name": "AES-256-GCM 认证解密",
                "status": "FAIL",
                "elapsed_ms": s2_ms,
                "detail": f"密文格式异常：{exc}",
            }
            return {
                "verified_ok": False,
                "sha256_matched": False,
                "failed_stage": 2,
                "error_code": "AES_GCM_MALFORMED_CIPHERTEXT",
                "error_detail": f"第 ② 步 AES-256-GCM 密文解析失败：{exc}",
                "total_elapsed_ms": round((time.perf_counter() - t_start) * 1000.0, 3),
                "pub_key_fingerprint_sha256": self.pub_key_fingerprint_sha256,
                "expected_sha256": expected_sha,
                "computed_sha256": None,
                "steps": steps,
                "crypto_artifacts": {
                    "rsa_cipher_bytes": len(rsa_block),
                    "aes_key_masked_hex": aes_masked,
                    "gcm_nonce_hex": nonce_hex,
                },
                "unsealed_payload": None,
            }

        # Stage 3: Lossless Gzip decompression
        t2 = time.perf_counter()
        try:
            raw_bytes = gzip.decompress(gzip_bytes)
            saving_pct = round((1.0 - (len(gzip_bytes) / max(1, len(raw_bytes)))) * 100.0, 1)
            s3_ms = round((time.perf_counter() - t2) * 1000.0, 3)
            steps[2] = {
                "step": 3,
                "name": "Gzip 字节流无损解压",
                "status": "PASS",
                "elapsed_ms": s3_ms,
                "detail": f"压缩流 {len(gzip_bytes)}B → 无损还原 UTF-8 明文 {len(raw_bytes)}B（节省 {saving_pct}%）",
            }
        except Exception as exc:
            s3_ms = round((time.perf_counter() - t2) * 1000.0, 3)
            steps[2] = {
                "step": 3,
                "name": "Gzip 字节流无损解压",
                "status": "FAIL",
                "elapsed_ms": s3_ms,
                "detail": f"Gzip 数据流解压异常：{exc}",
            }
            return {
                "verified_ok": False,
                "sha256_matched": False,
                "failed_stage": 3,
                "error_code": "GZIP_DECOMPRESS_FAILED",
                "error_detail": f"第 ③ 步 Gzip 无损解压失败：{exc}",
                "total_elapsed_ms": round((time.perf_counter() - t_start) * 1000.0, 3),
                "pub_key_fingerprint_sha256": self.pub_key_fingerprint_sha256,
                "expected_sha256": expected_sha,
                "computed_sha256": None,
                "steps": steps,
                "crypto_artifacts": {},
                "unsealed_payload": None,
            }

        # Stage 4: SHA-256 full-payload recomputation & anti-clock-inversion check
        t3 = time.perf_counter()
        computed_sha = hashlib.sha256(raw_bytes).hexdigest()
        sha_matched = computed_sha == expected_sha
        payload_obj: Optional[Dict[str, object]] = None
        clock_ok = False
        if sha_matched:
            payload_obj = json.loads(raw_bytes.decode("utf-8"))
            c_ep = float(payload_obj.get("collect_epoch", 0.0))
            u_ep = float(payload_obj.get("upload_epoch", 0.0))
            clock_ok = c_ep <= u_ep
        s4_ms = round((time.perf_counter() - t3) * 1000.0, 3)

        if not sha_matched:
            steps[3] = {
                "step": 4,
                "name": "SHA-256 摘要与时序核验",
                "status": "FAIL",
                "elapsed_ms": s4_ms,
                "detail": "解压明文重算 SHA-256 与信封头摘要不一致！",
            }
            return {
                "verified_ok": False,
                "sha256_matched": False,
                "failed_stage": 4,
                "error_code": "SHA256_DIGEST_MISMATCH",
                "error_detail": "第 ④ 步 SHA-256 完整性校验失败：重算摘要与随路摘要不符。",
                "total_elapsed_ms": round((time.perf_counter() - t_start) * 1000.0, 3),
                "pub_key_fingerprint_sha256": self.pub_key_fingerprint_sha256,
                "expected_sha256": expected_sha,
                "computed_sha256": computed_sha,
                "steps": steps,
                "crypto_artifacts": {},
                "unsealed_payload": None,
            }

        steps[3] = {
            "step": 4,
            "name": "SHA-256 摘要与时序核验",
            "status": "PASS",
            "elapsed_ms": s4_ms,
            "detail": f"64位哈希逐位吻合 · 防倒挂校验 {'collect ≤ upload 合规' if clock_ok else '异常'}",
        }

        return {
            "verified_ok": True,
            "sha256_matched": True,
            "failed_stage": None,
            "error_code": None,
            "error_detail": None,
            "total_elapsed_ms": round((time.perf_counter() - t_start) * 1000.0, 3),
            "pub_key_fingerprint_sha256": self.pub_key_fingerprint_sha256,
            "expected_sha256": expected_sha,
            "computed_sha256": computed_sha,
            "clock_order_valid": clock_ok,
            "steps": steps,
            "crypto_artifacts": {
                "rsa_cipher_bytes": len(rsa_block),
                "aes_key_masked_hex": aes_masked,
                "gcm_nonce_hex": nonce_hex,
                "gcm_tag_hex": gcm_tag_hex,
                "cipher_body_bytes": cipher_body_len,
                "gzip_bytes": len(gzip_bytes),
                "raw_bytes": len(raw_bytes),
                "saving_pct": saving_pct,
            },
            "unsealed_payload": payload_obj,
        }
