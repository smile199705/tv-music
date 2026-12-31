/* labels.js —— 英文标识符 → 中文显示名（只在中文界面生效；英文模式保持原标识符）。
   覆盖：GM 内置音色名、效果类型名、效果参数名。值仍是英文标识符（用于 API），仅显示层翻译。 */
import { getLang } from './i18n.js';

const PROGRAMS = {
  piano: '钢琴',
  e_piano: '电钢琴',
  guitar: '吉他',
  guitar_clean: '清音吉他',
  guitar_acoustic: '木吉他',
  guitar_muted: '闷音吉他',
  guitar_overdrive: '过载吉他',
  guitar_distortion: '失真吉他',
  bass: '贝斯',
  synth_bass: '合成贝斯',
  bass_pick: '拨片贝斯',
  strings: '弦乐',
  strings_slow: '柔和弦乐',
  choir: '合唱',
  voice_oohs: '人声',
  violin: '小提琴',
  viola: '中提琴',
  cello: '大提琴',
  contrabass: '低音提琴',
  harp: '竖琴',
  timpani: '定音鼓',
  flute: '长笛',
  oboe: '双簧管',
  clarinet: '单簧管',
  bassoon: '大管',
  french_horn: '圆号',
  trumpet: '小号',
  trombone: '长号',
  organ: '管风琴',
  organ_rock: '摇滚风琴',
  brass: '铜管',
  synth_lead: '合成主音',
  synth_lead_square: '方波主音',
  synth_lead_charang: '弹拨主音',
  synth_arp: '合成琶音',
  pad: '铺底音色',
  pad_polysynth: '合成铺底',
  drums: '鼓组',
};

const EFFECTS = {
  reverb: '混响',
  delay: '延迟',
  compressor: '压缩器',
  chorus: '合唱效果',
  distortion: '失真',
  gain: '增益',
  highpass: '高通滤波',
  lowpass: '低通滤波',
  limiter: '限制器',
  brickwall: '砖墙限制器',
  phaser: '移相器',
  vst3: '外部插件',
};

const PARAMS = {
  room_size: '房间大小',
  damping: '阻尼',
  wet_level: '湿声比例',
  dry_level: '干声比例',
  width: '宽度',
  freeze_mode: '冻结模式',
  delay_seconds: '延迟时间（秒）',
  feedback: '反馈',
  mix: '混合比例',
  threshold_db: '阈值（分贝）',
  ratio: '压缩比',
  attack_ms: '启动时间（毫秒）',
  release_ms: '释放时间（毫秒）',
  rate_hz: '速率（赫兹）',
  depth: '深度',
  centre_delay_ms: '中心延迟（毫秒）',
  drive_db: '驱动（分贝）',
  gain_db: '增益（分贝）',
  cutoff_frequency_hz: '截止频率（赫兹）',
  ceiling_db: '上限（分贝）',
  centre_frequency_hz: '中心频率（赫兹）',
};

function pick(map, key) {
  const k = String(key == null ? '' : key);
  if (getLang() === 'en') return k;
  return map[k] || k;
}

export function programLabel(name) { return pick(PROGRAMS, name); }
export function effectLabel(kind) { return pick(EFFECTS, kind); }
export function effectParamLabel(key) { return pick(PARAMS, key); }
