/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        sidebar: {
          DEFAULT: '#111827',
          hover: '#1F2937',
          border: '#1F2937',
        },
        primary: {
          DEFAULT: '#5F259F',
          deep: '#4B168C',
          secondary: '#7B3FC6',
          hover: '#6D31B5',
          soft: '#F3EAFE',
        },
        workspace: '#F7F7FA',
        ink: {
          DEFAULT: '#172033',
          muted: '#697386',
        },
        surface: {
          DEFAULT: '#FFFFFF',
          border: '#E8E8EF',
        },
        success: '#159B72',
        warning: '#D99A23',
        danger: '#DC3545',
      },
      boxShadow: {
        card: '0 1px 2px 0 rgba(23, 32, 51, 0.04), 0 4px 12px -2px rgba(95, 37, 159, 0.06)',
        elevated: '0 10px 30px -10px rgba(75, 22, 140, 0.14)',
      },
    },
  },
  plugins: [],
};
