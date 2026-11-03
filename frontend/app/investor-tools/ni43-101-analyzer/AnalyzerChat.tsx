"use client";

import { useRef, useState } from "react";
import ChatInterface from "@/components/ChatInterface";

/**
 * The analyzer's "Try asking" examples and the Socrates embed under them.
 *
 * A tapped example is sent through ChatInterface's `initialPrompt`, which
 * sends once per mount; a new `key` per tap mounts a fresh conversation so a
 * second example is sent too. That replaces the conversation on screen. A
 * signed-in reader's earlier dialogue is saved and stays under "Full page";
 * a signed-out tap shows the sign-in prompt and is sent after sign-in.
 */
export default function AnalyzerChat({ examples }: { examples: string[] }) {
  const [asked, setAsked] = useState<{ prompt: string; run: number } | null>(
    null,
  );
  const chatRef = useRef<HTMLDivElement>(null);

  const ask = (prompt: string) => {
    setAsked((prev) => ({ prompt, run: (prev?.run ?? 0) + 1 }));
    chatRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  return (
    <>
      <section className="px-4 sm:px-6 lg:px-8 pb-4">
        <div className="max-w-4xl mx-auto">
          <p className="text-xs text-slate-500 mb-2 text-center">Try asking:</p>
          <div className="flex flex-wrap gap-2 justify-center">
            {examples.map((q) => (
              <button
                key={q}
                type="button"
                onClick={() => ask(q)}
                className="min-h-11 text-left text-xs px-3 py-1.5 rounded-full bg-slate-800/50 border border-slate-700/50 text-slate-300 transition-colors hover:border-gold-500/50 hover:text-gold-300"
              >
                {q}
              </button>
            ))}
          </div>
        </div>
      </section>

      <section ref={chatRef} className="py-6 px-4 sm:px-6 lg:px-8 scroll-mt-20">
        <div className="max-w-4xl mx-auto">
          <ChatInterface key={asked?.run ?? 0} initialPrompt={asked?.prompt} />
        </div>
      </section>
    </>
  );
}
