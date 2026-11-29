// Quick pick | Full shoot (docs/V2-PLAN.md §9.2 step 1). Quick pick is v1,
// unchanged, and the default.

export default function ModeSwitch({ mode, onChange, disabled = false }) {
  return (
    <div className="mode-switch" role="group" aria-label="Mode">
      {[["quick", "Quick pick"], ["shoot", "Full shoot"]].map(([id, label]) => (
        <button
          key={id}
          type="button"
          aria-pressed={mode === id}
          disabled={disabled}
          onClick={() => mode !== id && onChange(id)}
        >
          {label}
        </button>
      ))}
    </div>
  );
}
