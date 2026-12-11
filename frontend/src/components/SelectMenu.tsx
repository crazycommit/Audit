import { useEffect, useRef, useState } from 'react'
import { Check, ChevronDown } from 'lucide-react'

export interface SelectOption {
  value: string
  label: string
}

interface SelectMenuProps {
  value: string
  options: readonly SelectOption[]
  onChange: (value: string) => void
  ariaLabel?: string
  size?: 'xs' | 'sm' | 'md'
  placement?: 'bottom' | 'top'
  align?: 'left' | 'right'
  mono?: boolean
  className?: string
}

const SIZE_CLASSES: Record<NonNullable<SelectMenuProps['size']>, string> = {
  xs: 'h-7 px-2.5 text-[11px]',
  sm: 'h-8 px-2.5 text-xs',
  md: 'h-9 px-2.5 text-xs',
}

export function SelectMenu({
  value,
  options,
  onChange,
  ariaLabel,
  size = 'md',
  placement = 'bottom',
  align = 'left',
  mono = false,
  className = '',
}: SelectMenuProps) {
  const [open, setOpen] = useState(false)
  const containerRef = useRef<HTMLDivElement | null>(null)

  const selected = options.find((opt) => opt.value === value) ?? options[0]

  useEffect(() => {
    if (!open) return
    const onMouseDown = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false)
      }
    }
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation()
        setOpen(false)
      }
    }
    window.addEventListener('mousedown', onMouseDown)
    window.addEventListener('keydown', onKeyDown, true)
    return () => {
      window.removeEventListener('mousedown', onMouseDown)
      window.removeEventListener('keydown', onKeyDown, true)
    }
  }, [open])

  return (
    <div ref={containerRef} className={`relative inline-flex ${className}`}>
      <button
        type="button"
        aria-label={ariaLabel}
        aria-haspopup="listbox"
        aria-expanded={open}
        onClick={() => setOpen((prev) => !prev)}
        className={`inline-flex w-full items-center justify-between gap-2 rounded border border-zinc-200 bg-white text-zinc-800 transition hover:border-zinc-300 focus:border-zinc-950 focus:outline-none ${SIZE_CLASSES[size]} ${
          mono ? 'font-mono' : ''
        }`}
      >
        <span className="truncate">{selected?.label ?? value}</span>
        <ChevronDown className="h-3.5 w-3.5 shrink-0 text-zinc-400" />
      </button>

      {open && (
        <div
          role="listbox"
          className={`absolute z-40 min-w-full w-max max-w-[280px] rounded border border-zinc-200 bg-white py-1 shadow-sm ${
            placement === 'top' ? 'bottom-full mb-1' : 'top-full mt-1'
          } ${align === 'right' ? 'right-0' : 'left-0'}`}
        >
          {options.map((opt) => {
            const active = opt.value === value
            return (
              <button
                key={opt.value}
                type="button"
                role="option"
                aria-selected={active}
                onClick={() => {
                  onChange(opt.value)
                  setOpen(false)
                }}
                className={`flex w-full items-center justify-between gap-3 px-2.5 py-1.5 text-left text-xs transition ${
                  active
                    ? 'bg-zinc-50 font-medium text-zinc-950'
                    : 'text-zinc-700 hover:bg-zinc-50'
                } ${mono ? 'font-mono text-[11px]' : ''}`}
              >
                <span className="truncate">{opt.label}</span>
                {active && <Check className="h-3 w-3 shrink-0 text-zinc-950" />}
              </button>
            )
          })}
        </div>
      )}
    </div>
  )
}
