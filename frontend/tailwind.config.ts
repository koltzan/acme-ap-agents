import type { Config } from 'tailwindcss'

// gray/blue scales point at CSS variables, so a theme class on <html> swaps the whole palette.
const scale = (name: string, steps: number[]) =>
  Object.fromEntries(steps.map((s) => [s, `rgb(var(--palette-${name}-${s}) / <alpha-value>)`]))

export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  darkMode: 'class',
  theme: {
    extend: {
      colors: {
        gray: scale('gray', [50, 100, 200, 300, 400, 500, 600, 700, 800, 900, 950]),
        blue: scale('blue', [50, 100, 200, 300, 400, 500, 600, 700, 800, 900]),
      },
      fontFamily: { serif: ['"Iowan Old Style"', '"Palatino Linotype"', 'Palatino', 'Georgia', 'serif'] },
      keyframes: {
        'fade-slide-in': { from: { opacity: '0', transform: 'translateY(4px)' }, to: { opacity: '1', transform: 'translateY(0)' } },
        'baton-pulse': { '0%,100%': { opacity: '0.55' }, '50%': { opacity: '1' } },
      },
      animation: {
        'fade-slide-in': 'fade-slide-in 180ms ease-out both',
        'baton-pulse': 'baton-pulse 1.6s ease-in-out infinite',
      },
    },
  },
  plugins: [],
} satisfies Config
