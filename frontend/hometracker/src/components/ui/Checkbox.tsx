import { Check } from 'lucide-react';

interface CheckboxProps {
  checked: boolean;
  onChange: () => void;
  disabled?: boolean;
  className?: string;
}

export const Checkbox = ({ checked, onChange, disabled = false, className = '' }: CheckboxProps) => {
  return (
    <div 
      role="checkbox"
      aria-checked={checked}
      aria-disabled={disabled}
      onClick={(e) => {
        e.stopPropagation();
        if (!disabled) {
          onChange();
        }
      }}
      className={`
        w-6 h-6 rounded-lg border-2 flex items-center justify-center transition-all
        ${disabled ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer'}
        ${checked 
          ? 'bg-emerald-500 border-emerald-500 text-neutral-950 shadow-[0_0_15px_rgba(16,185,129,0.4)]' 
          : `border-neutral-700 bg-neutral-800 ${disabled ? '' : 'hover:border-neutral-500'}`}
        ${className}
      `}
    >
      {checked && <Check size={18} strokeWidth={4} className="animate-in zoom-in duration-200" />}
    </div>
  );
};
