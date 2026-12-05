import { useEffect, useState } from "react";
import { Sun, Moon } from "lucide-react";

const KEY = "theme"; // saved choice: "light" | "dark"; absent means follow the OS
const QUERY = "(prefers-color-scheme: dark)";

export function useTheme() {
  const [saved, setSaved] = useState(() => {
    try { return localStorage.getItem(KEY); } catch { return null; }
  });
  const [systemDark, setSystemDark] = useState(() => window.matchMedia(QUERY).matches);

  useEffect(() => {
    const mq = window.matchMedia(QUERY);
    const onChange = (e) => setSystemDark(e.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  const theme = saved || (systemDark ? "dark" : "light");

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);

  const toggle = () => {
    const next = theme === "dark" ? "light" : "dark";
    setSaved(next);
    try { localStorage.setItem(KEY, next); } catch { /* storage blocked, still works this session */ }
  };

  return [theme, toggle];
}

export function ThemeToggle({ theme, onToggle }) {
  return (
    <label className="theme">
      <span className="theme-text">Switch theme</span>
      <button
        type="button"
        role="switch"
        aria-checked={theme === "dark"}
        aria-label="Dark mode"
        className="switch"
        onClick={onToggle}
      >
        <span className="knob">
          <Sun size={14} className="sun" aria-hidden="true" />
          <Moon size={14} className="moon" aria-hidden="true" />
        </span>
      </button>
    </label>
  );
}