import type { ReactNode } from "react";

/**
 * A row of toggle chips, each a button with aria-pressed. `value` is the
 * key that is on (single-select) or the keys that are on (multi-select).
 * `onSelect` gets the clicked chip's key and the caller decides what that
 * means -- set it, or add / remove it -- so a click can also fetch, track or
 * navigate.
 *
 * Each variant began as the classes its pages had in their own copies
 * (docs/DATA_EXPORTS.md §5.2 F2); all four then gained the phone floor.
 * `classes` replaces the variant for a one-off look.
 *
 *   chip     gold, round
 *   segment  gold, squarer and larger: a choice that changes a file's shape
 *   tab      gold, rounded-lg: the window or mode a board shows
 *   pill     slate and small: a filter or sort over a table
 *
 * All four are 44x44 on phones; a one-off `classes` look must carry that
 * floor itself (PHONE_TARGET).
 *
 * `children` follow the chips inside the same row (a "clear" button).
 */

export type ChipKey = string | number | null;

export interface ChipOption<K extends ChipKey> {
  key: K;
  label: ReactNode;
}

export interface ChipClasses {
  base: string;
  on: string;
  off: string;
}

// Every look is at least 44x44 under md (768px), the site's phone cut-off
// (tests/mobile/touch-targets.spec.ts), and steps down from there as the
// controls that bypass ui/Button do.
export const PHONE_TARGET = "min-h-11 min-w-11 md:min-w-0";

const VARIANTS = {
  chip: {
    base: `${PHONE_TARGET} rounded-full border px-3 text-xs transition-colors md:min-h-[30px]`,
    on: "border-gold-500 bg-gold-500/15 text-gold-300",
    off: "border-slate-600 text-slate-400 hover:border-slate-400",
  },
  segment: {
    base: `${PHONE_TARGET} rounded-md border px-4 text-sm transition-colors md:min-h-9`,
    on: "border-gold-500 bg-gold-500/15 text-gold-300",
    off: "border-slate-600 text-slate-300 hover:border-slate-400",
  },
  tab: {
    base: `${PHONE_TARGET} px-3 py-1.5 text-sm rounded-lg border transition-colors md:min-h-0`,
    on: "bg-gold-500/15 text-gold-300 border-gold-500/40",
    off: "text-slate-400 border-slate-700 hover:text-slate-200 hover:bg-slate-800/60",
  },
  pill: {
    base: `${PHONE_TARGET} px-3 py-1 text-xs rounded-full border transition-colors md:min-h-0`,
    on: "bg-slate-700 text-slate-100 border-slate-500",
    off: "text-slate-400 border-slate-700 hover:text-slate-200",
  },
} satisfies Record<string, ChipClasses>;

export type ChipVariant = keyof typeof VARIANTS;

export interface ChipGroupProps<K extends ChipKey> {
  options: readonly ChipOption<K>[];
  /** null: nothing on (unless an option's key is null). */
  value: K | readonly K[] | null;
  onSelect: (key: K) => void;
  variant?: ChipVariant;
  classes?: ChipClasses;
  /** The row's classes. */
  className?: string;
  role?: "group";
  "aria-label"?: string;
  disabled?: boolean;
  children?: ReactNode;
}

export default function ChipGroup<K extends ChipKey>({
  options,
  value,
  onSelect,
  variant = "chip",
  classes,
  className = "flex flex-wrap gap-2",
  role,
  "aria-label": ariaLabel,
  disabled,
  children,
}: ChipGroupProps<K>) {
  const look = classes ?? VARIANTS[variant];
  const isOn = (key: K) =>
    Array.isArray(value)
      ? (value as readonly K[]).includes(key)
      : value === key;
  return (
    <div className={className} role={role} aria-label={ariaLabel}>
      {/* Keyed by position: two options may share a key (a blank exchange
          beside "All markets"), and a button holds no state to keep. */}
      {options.map((o, i) => {
        const on = isOn(o.key);
        return (
          <button
            key={i}
            type="button"
            disabled={disabled}
            aria-pressed={on}
            onClick={() => onSelect(o.key)}
            className={`${look.base} ${on ? look.on : look.off}`}
          >
            {o.label}
          </button>
        );
      })}
      {children}
    </div>
  );
}
