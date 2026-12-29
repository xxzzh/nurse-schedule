/**
 * Privacy-safe clinical voice announcement engine.
 * 1. Plays a gentle two-tone chime via Web Audio API.
 * 2. Speaks ONLY the privacy-masked Mandarin prompt (e.g. "李雪1月5日大夜班请假，请查收。"),
 *    strictly omitting any personal medical/family leave reason.
 */

const VOICE_MUTE_KEY = 'nurse_schedule_voice_muted';

export function isVoiceMuted(): boolean {
  return localStorage.getItem(VOICE_MUTE_KEY) === '1';
}

export function setVoiceMuted(muted: boolean): void {
  localStorage.setItem(VOICE_MUTE_KEY, muted ? '1' : '0');
}

function playGentleChime(): void {
  try {
    const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = new AudioCtx();
    const now = ctx.currentTime;

    const notes = [880, 1174.66]; // A5 -> D6 clean clinical chime
    notes.forEach((freq, idx) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = 'sine';
      osc.frequency.setValueAtTime(freq, now + idx * 0.16);
      gain.gain.setValueAtTime(0.001, now + idx * 0.16);
      gain.gain.exponentialRampToValueAtTime(0.14, now + idx * 0.16 + 0.03);
      gain.gain.exponentialRampToValueAtTime(0.001, now + idx * 0.16 + 0.25);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(now + idx * 0.16);
      osc.stop(now + idx * 0.16 + 0.28);
    });
  } catch {
    // Ignore autoplay restriction errors gracefully
  }
}

export function speakPrivacySafeAlert(voiceText: string, forceSpeak = false): boolean {
  if (!forceSpeak && isVoiceMuted()) {
    return false;
  }
  playGentleChime();
  if (typeof window === 'undefined' || !('speechSynthesis' in window)) {
    return false;
  }
  try {
    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(voiceText);
    utter.lang = 'zh-CN';
    utter.rate = 0.96;
    utter.pitch = 1.02;
    utter.volume = 1.0;

    const voices = window.speechSynthesis.getVoices();
    const zhVoice = voices.find((v) => v.lang.toLowerCase().includes('zh'));
    if (zhVoice) {
      utter.voice = zhVoice;
    }
    window.speechSynthesis.speak(utter);
    return true;
  } catch {
    return false;
  }
}
