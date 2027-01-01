// Shown for a wrong or old journey link. We don't know her language here, so all three.
export default function NotFound() {
  return (
    <main className="mx-auto flex min-h-screen max-w-md flex-col justify-center gap-3 p-6 text-center">
      <div className="text-5xl" aria-hidden>🔍</div>
      <p lang="kn" className="text-lg">ಈ ಲಿಂಕ್ ಸರಿಯಿಲ್ಲ. ಚಾಟ್‌ನಲ್ಲಿ ಹೊಸ ಲಿಂಕ್ ಕೇಳಿ.</p>
      <p lang="hi" className="text-lg">यह लिंक सही नहीं है। चैट में नया लिंक माँगें।</p>
      <p lang="en" className="text-lg">This link isn&apos;t right. Ask for a new link in the chat.</p>
    </main>
  );
}
