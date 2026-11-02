import { useTranslation } from "react-i18next";

import { DEFAULT_LANGUAGE, isLanguage } from "../i18n";
import { translateApiMessage } from "../i18n/apiMessages";

interface Props {
  kind: "info" | "warn" | "error";
  title: string;
  // Messages from the API (English); shown in the page language.
  items: readonly string[];
}

export function useApiMessage(): (message: string) => string {
  const { i18n } = useTranslation();
  const language = isLanguage(i18n.language) ? i18n.language : DEFAULT_LANGUAGE;
  return (message) => translateApiMessage(message, language);
}

export function Notice({ kind, title, items }: Props) {
  const translate = useApiMessage();
  if (items.length === 0) return null;
  return (
    <div className={`notice ${kind}`} role={kind === "error" ? "alert" : undefined}>
      <strong>{title}</strong>
      <ul>
        {items.map((item, i) => (
          <li key={i}>{translate(item)}</li>
        ))}
      </ul>
    </div>
  );
}
