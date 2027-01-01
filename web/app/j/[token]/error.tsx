"use client";

// The backend didn't answer (e.g. the free Render server is waking up).
export default function JourneyError({ reset }: { error: Error; reset: () => void }) {
  return (
    <main className="mx-auto flex min-h-screen max-w-md flex-col justify-center gap-3 p-6 text-center">
      <div className="text-5xl" aria-hidden>⏳</div>
      <p lang="kn" className="text-lg">ಪುಟ ತೆರೆಯಲಾಗಲಿಲ್ಲ. ಸ್ವಲ್ಪ ಸಮಯದ ನಂತರ ಮತ್ತೆ ಪ್ರಯತ್ನಿಸಿ.</p>
      <p lang="hi" className="text-lg">पेज नहीं खुला। थोड़ी देर बाद फिर कोशिश करें।</p>
      <p lang="en" className="text-lg">The page didn&apos;t load. Please try again in a minute.</p>
      <button
        onClick={reset}
        className="mt-4 min-h-12 rounded-2xl bg-emerald-700 px-6 py-3 text-lg font-semibold text-white"
      >
        ↻
      </button>
    </main>
  );
}
