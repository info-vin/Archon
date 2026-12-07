import { useCallback, useEffect, useRef, useState } from 'react';
import { REIGNS_ASSETS } from './reignsAssets';

const MUTE_STORAGE_KEY = 'archon_reigns_muted';

function safePlay(audio: HTMLAudioElement): void {
  try {
    const res = audio.play();
    if (res && typeof res.catch === 'function') {
      res.catch(() => {
        // Browser Autoplay policy: silently wait for next user gesture
      });
    }
  } catch {
    // Environments without HTMLMediaElement.play support
  }
}

export function useReignsAudio(defaultTrack: string, defaultBgmVol: number, defaultSfxVol: number, isDanger: boolean) {
  const [isMuted, setIsMuted] = useState<boolean>(() => {
    try {
      return localStorage.getItem(MUTE_STORAGE_KEY) === 'true';
    } catch {
      return false;
    }
  });
  const [unlocked, setUnlocked] = useState(false);
  const bgmRef = useRef<HTMLAudioElement | null>(null);
  const currentTrackRef = useRef<string>('');

  const ensureBgm = useCallback(
    (trackKey: string) => {
      const src = REIGNS_ASSETS.audio[trackKey] || REIGNS_ASSETS.audio[defaultTrack];
      if (!src || typeof Audio === 'undefined') return;
      if (!bgmRef.current) {
        bgmRef.current = new Audio(src);
        bgmRef.current.loop = true;
      } else if (currentTrackRef.current !== src) {
        bgmRef.current.src = src;
      }
      currentTrackRef.current = src;
      bgmRef.current.volume = isMuted ? 0 : Math.max(0, Math.min(1, defaultBgmVol));
      if (!isMuted) {
        safePlay(bgmRef.current);
      }
    },
    [defaultBgmVol, defaultTrack, isMuted],
  );

  const unlockAndPlay = useCallback(() => {
    setUnlocked(true);
    ensureBgm(isDanger ? 'bgm_hacking' : defaultTrack);
  }, [defaultTrack, ensureBgm, isDanger]);

  useEffect(() => {
    if (!unlocked) return;
    ensureBgm(isDanger ? 'bgm_hacking' : defaultTrack);
  }, [defaultTrack, ensureBgm, isDanger, unlocked]);

  useEffect(() => {
    return () => {
      if (bgmRef.current) {
        bgmRef.current.pause();
        bgmRef.current = null;
      }
    };
  }, []);

  const toggleMute = useCallback(() => {
    setIsMuted((prev) => {
      const next = !prev;
      try {
        localStorage.setItem(MUTE_STORAGE_KEY, String(next));
      } catch {
        // ignore storage quota errors
      }
      if (bgmRef.current) {
        bgmRef.current.volume = next ? 0 : Math.max(0, Math.min(1, defaultBgmVol));
        if (!next) {
          safePlay(bgmRef.current);
        }
      }
      return next;
    });
  }, [defaultBgmVol]);

  const playSfx = useCallback(
    (sfxKey: keyof typeof REIGNS_ASSETS.audio) => {
      if (isMuted || typeof Audio === 'undefined') return;
      const src = REIGNS_ASSETS.audio[sfxKey];
      if (!src) return;
      const audio = new Audio(src);
      audio.volume = Math.max(0, Math.min(1, defaultSfxVol));
      safePlay(audio);
    },
    [defaultSfxVol, isMuted],
  );

  return { isMuted, toggleMute, unlockAndPlay, playSfx };
}
