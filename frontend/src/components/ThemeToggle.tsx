import { nextPref, useTheme, type ThemePref } from "../theme";
import { IconMonitor, IconMoon, IconSun } from "./Icons";

const NAME: Record<ThemePref, string> = { light: "Light", dark: "Dark", system: "Match device" };

/** One small button that steps through the colour themes: it shows the current choice (sun,
 *  moon, or a monitor for "match device") and says what a click switches to. Used in the
 *  website's top bar and the app's sidebar foot (where it also fits the folded sidebar). */
export default function ThemeToggle({ className = "", size = 18 }: { className?: string; size?: number }) {
  const { pref, theme, systemDark, setPref } = useTheme();
  const next = nextPref(pref, systemDark);
  const now = pref === "system" ? `${NAME.system} (${theme})` : NAME[pref];
  const label = `Theme: ${now}. Switch to ${NAME[next].toLowerCase()}`;
  const Icon = pref === "light" ? IconSun : pref === "dark" ? IconMoon : IconMonitor;
  return (
    <button type="button" className={`theme-toggle ${className}`.trim()} onClick={() => setPref(next)}
      aria-label={label} title={label} data-pref={pref}>
      <Icon size={size} />
    </button>
  );
}
