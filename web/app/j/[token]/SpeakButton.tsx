"use client";

import { useEffect, useState } from "react";
import type { Lang } from "@/lib/journey";

// Reads a card aloud with the phone's own text-to-speech (free, nothing leaves the phone).
export default function SpeakButton({
  text,
  lang,
  label,
  noVoice,
}: {
  text: string;
  lang: Lang;
  label: string;
  noVoice: string;
}) {
  const [speaking, setSpeaking] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [supported, setSupported] = useState(true);

  useEffect(() => {
    if (typeof window === "undefined" || !("speechSynthesis" in window)) {
      setSupported(false);
      return;
    }
    // Voices load in the background on some browsers; ask once so they're ready.
    window.speechSynthesis.getVoices();
    return () => window.speechSynthesis.cancel();
  }, []);

  if (!supported) return null;

  function speak() {
    const synth = window.speechSynthesis;
    if (speaking) {
      synth.cancel();
      setSpeaking(false);
      return;
    }
    const code = `${lang}-IN`;
    const voices = synth.getVoices();
    const voice =
      voices.find((v) => v.lang.replace("_", "-").toLowerCase() === code.toLowerCase()) ||
      voices.find((v) => v.lang.toLowerCase().startsWith(lang));
    // No Kannada/Hindi voice: an English voice would read it wrongly, so say so instead.
    if (voices.length > 0 && !voice && lang !== "en") {
      setMessage(noVoice);
      return;
    }
    synth.cancel();
    const u = new SpeechSynthesisUtterance(text);
    u.lang = code;
    if (voice) u.voice = voice;
    u.rate = 0.9;
    u.onend = () => setSpeaking(false);
    u.onerror = () => setSpeaking(false);
    setMessage(null);
    setSpeaking(true);
    synth.speak(u);
  }

  return (
    <div className="flex flex-col items-end">
      <button
        type="button"
        onClick={speak}
        aria-label={label}
        aria-pressed={speaking}
        className={`flex h-11 w-11 items-center justify-center rounded-full border-2 text-xl ${
          speaking ? "border-[#0d5c4a] bg-[#0d5c4a] text-white" : "border-[#0d5c4a] bg-white"
        }`}
      >
        <span aria-hidden>{speaking ? "⏹" : "🔊"}</span>
      </button>
      {message && <p className="mt-1 max-w-40 text-right text-xs text-amber-800">{message}</p>}
    </div>
  );
}
