/**
 * Shared Statutory + Plain-Chinese Warning Level & Sampling Tier Labels
 * Unified across Panorama Sandbox, Analysis Cabin, Alert Triage, and KA59 Devices pages.
 */

export const ALARM_LABEL_CN = {
  NORMAL: '正常平稳',
  BLUE: 'IV级·蓝色关注',
  YELLOW: 'III级·黄色注意',
  ORANGE: 'II级·橙色警戒',
  RED: 'I级·红色撤人',
};

export function formatAlarmLabel(level) {
  return ALARM_LABEL_CN[level] || ALARM_LABEL_CN.NORMAL;
}

/**
 * Converts raw sampling interval seconds (1800 / 600 / 300 / 60 / 10) into plain Chinese tier names.
 * @param {number} tierSec
 * @param {'short'|'full'} mode
 */
export function formatSamplingTier(tierSec, mode = 'short') {
  const s = Number(tierSec || 1800);
  if (s <= 10) {
    return mode === 'full' ? '采集频率：应急挡 (10秒/次)' : '应急挡(10秒)';
  }
  if (s <= 60) {
    return mode === 'full' ? '采集频率：警戒挡 (1分钟/次)' : '警戒挡(1分)';
  }
  if (s <= 300) {
    return mode === 'full' ? '采集频率：加密挡 (5分钟/次)' : '加密挡(5分)';
  }
  if (s <= 600) {
    return mode === 'full' ? '采集频率：关注挡 (10分钟/次)' : '关注挡(10分)';
  }
  return mode === 'full' ? '采集频率：常规挡 (30分钟/次)' : '常规挡(30分)';
}

export function samplingTierLevelKey(tierSec) {
  const s = Number(tierSec || 1800);
  if (s <= 10) return 'RED';
  if (s <= 60) return 'ORANGE';
  if (s <= 300) return 'YELLOW';
  if (s <= 600) return 'BLUE';
  return 'NORMAL';
}
