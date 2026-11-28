import { useState } from "react";
import { ChatPane } from "./components/ChatPane";
import { EvalPortal } from "./components/EvalPortal";
import { VocabLabPortal } from "./vocab/VocabLabPortal";

function App() {
  const [showEval, setShowEval] = useState(false);
  const [showVocab, setShowVocab] = useState(false);

  return (
    <div className="flex h-screen w-full overflow-hidden bg-surface-0 font-sans text-text-primary">
      <ChatPane />
      <button
        type="button"
        onClick={() => setShowVocab(true)}
        className="fixed bottom-4 right-48 text-xs text-text-secondary hover:text-text-primary transition-colors underline decoration-dotted"
      >
        Vocab Lab
      </button>
      <button
        type="button"
        onClick={() => setShowEval(true)}
        className="fixed bottom-4 right-28 text-xs text-text-secondary hover:text-text-primary transition-colors underline decoration-dotted"
      >
        Eval Portal
      </button>
      <a
        href="/docs/"
        target="_blank"
        rel="noopener noreferrer"
        className="fixed bottom-4 right-4 text-xs text-text-secondary hover:text-text-primary transition-colors underline decoration-dotted"
      >
        API Docs
      </a>
      {showEval && <EvalPortal onClose={() => setShowEval(false)} />}
      {showVocab && (
        <div className="fixed inset-0 z-50 bg-surface-0">
          <VocabLabPortal onClose={() => setShowVocab(false)} />
        </div>
      )}
    </div>
  );
}

export default App;
