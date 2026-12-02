/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,jsx}"],
  darkMode: 'class',
  safelist: [
    // Dynamic color classes used in components
    'bg-accent-blue/10', 'bg-accent-blue/20', 'bg-accent-teal/10', 'bg-accent-teal/20',
    'bg-accent-purple/10', 'bg-accent-purple/20', 'bg-esg-green/10', 'bg-esg-green/20',
    'bg-esg-amber/10', 'bg-esg-amber/20', 'bg-esg-red/10', 'bg-esg-red/20',
    'text-accent-blue', 'text-accent-teal', 'text-accent-purple', 'text-accent-cyan',
    'text-esg-green', 'text-esg-amber', 'text-esg-red',
    'border-accent-blue/20', 'border-accent-teal/20', 'border-accent-purple/20',
    'border-esg-green/20', 'border-esg-amber/20', 'border-esg-red/20',
    'from-accent-blue/20', 'from-accent-blue/5', 'to-accent-blue/5',
    'from-esg-green/20', 'from-esg-green/5', 'to-esg-green/5',
    'from-esg-red/20', 'from-esg-red/5', 'to-esg-red/5',
    'from-esg-amber/20', 'from-esg-amber/5', 'to-esg-amber/5',
    'border-white/50/20',
  ],
  theme: {
    extend: {
      colors: {
        // Theme colours are CSS variables (src/index.css): "white" is the foreground ink and "dark-*" the surfaces, so the
        // same classes render the dark theme and the light theme. ink / snow are fixed colours for text on accent fills.
        white: 'rgb(var(--c-fg) / <alpha-value>)',
        ink: 'rgb(var(--c-ink) / <alpha-value>)', // text/icons on accent fills: dark in the dark theme, white in the light theme
        snow: '#ffffff',
        dark: {
          900: 'rgb(var(--c-d900) / <alpha-value>)',
          800: 'rgb(var(--c-d800) / <alpha-value>)',
          700: 'rgb(var(--c-d700) / <alpha-value>)',
          600: 'rgb(var(--c-d600) / <alpha-value>)',
          500: 'rgb(var(--c-d500) / <alpha-value>)',
          400: 'rgb(var(--c-d400) / <alpha-value>)',
        },
        light: {
          50: '#f8fafc',
          100: '#f1f5f9',
          200: '#e2e8f0',
          300: '#cbd5e1',
          400: '#94a3b8',
          500: '#64748b',
          600: '#475569',
          700: '#334155',
          800: '#1e293b',
        },
        accent: {
          blue: 'rgb(var(--c-blue) / <alpha-value>)',
          teal: 'rgb(var(--c-teal) / <alpha-value>)',
          purple: 'rgb(var(--c-purple) / <alpha-value>)',
          cyan: 'rgb(var(--c-cyan) / <alpha-value>)',
        },
        esg: {
          green: 'rgb(var(--c-green) / <alpha-value>)',
          amber: 'rgb(var(--c-amber) / <alpha-value>)',
          red: 'rgb(var(--c-red) / <alpha-value>)',
          teal: 'rgb(var(--c-esgteal) / <alpha-value>)',
        },
      },
      backgroundImage: {
        'gradient-radial': 'radial-gradient(var(--tw-gradient-stops))',
        'glass-gradient': 'linear-gradient(135deg, rgba(255,255,255,0.05) 0%, rgba(255,255,255,0.02) 100%)',
      },
      backdropBlur: {
        xs: '2px',
      },
      boxShadow: {
        'glass': '0 8px 32px 0 rgba(0, 0, 0, 0.37)',
        'glass-sm': '0 4px 16px 0 rgba(0, 0, 0, 0.25)',
        'glass-light': '0 4px 24px 0 rgba(0, 0, 0, 0.06)',
        'card-light': '0 1px 3px rgba(0,0,0,0.08), 0 4px 16px rgba(0,0,0,0.04)',
        'neon-blue': '0 0 20px rgba(79, 140, 247, 0.3)',
        'neon-green': '0 0 20px rgba(6, 214, 160, 0.3)',
      },
      animation: {
        'pulse-slow': 'pulse 3s cubic-bezier(0.4, 0, 0.6, 1) infinite',
        'fade-in': 'fadeIn 0.5s ease-out',
        'slide-up': 'slideUp 0.3s ease-out',
      },
      keyframes: {
        fadeIn: {
          '0%': { opacity: '0' },
          '100%': { opacity: '1' },
        },
        slideUp: {
          '0%': { opacity: '0', transform: 'translateY(10px)' },
          '100%': { opacity: '1', transform: 'translateY(0)' },
        },
      },
    },
  },
  plugins: [],
}
