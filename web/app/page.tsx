import { chatLink, whatsappLink } from "@/lib/journey";

// There's nothing public here: each woman opens her own /j/<token> link from the chat.
export default function Home() {
  const chat = chatLink();
  const talk = chat || whatsappLink();
  return (
    <main className="mx-auto flex min-h-screen max-w-md flex-col justify-center gap-4 p-6 text-center">
      <h1 className="text-3xl font-bold text-emerald-800">UdyamSaathi</h1>
      <p lang="kn" className="text-lg">ಚಾಟ್‌ನಲ್ಲಿ ಬಂದ ಲಿಂಕ್ ತೆರೆಯಿರಿ.</p>
      <p lang="hi" className="text-lg">चैट में आया लिंक खोलें।</p>
      <p lang="en" className="text-lg">Open the link you got in the chat.</p>
      {talk && (
        <a href={talk} className="mt-4 rounded-2xl bg-emerald-700 px-6 py-4 text-lg font-semibold text-white">
          {chat ? "Chat" : "WhatsApp"}
        </a>
      )}
    </main>
  );
}
