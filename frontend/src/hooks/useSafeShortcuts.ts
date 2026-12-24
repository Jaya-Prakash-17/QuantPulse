import { useEffect } from "react";
import type { RefObject } from "react";

import { STYLE_PROFILES } from "../constants/styles";
import type { StyleProfile } from "../types/api";

export function isEditableElement(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) {
    return false;
  }
  const tag = target.tagName.toUpperCase();
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") {
    return true;
  }
  return Boolean(target.isContentEditable || target.closest("[contenteditable='true']"));
}

interface UseSafeShortcutsOptions {
  enabled: boolean;
  rowCount: number;
  selectedIndex: number;
  onSelectIndex: (nextIndex: number) => void;
  onSelectStyle: (style: StyleProfile) => void;
  onToggleTicket: () => void;
  onEscape?: () => void;
  searchInputRef?: RefObject<HTMLInputElement | null>;
}

/**
 * UI-004 Safe Keyboard Shortcuts:
 * - Strictly ignored inside <input>, <textarea>, <select>, or contenteditable.
 * - J/K moves row selection, 1-5 switches style tab, / focuses search, T toggles drawer.
 * - NEVER submits or stages orders directly via keyboard.
 */
export function useSafeShortcuts({
  enabled,
  rowCount,
  selectedIndex,
  onSelectIndex,
  onSelectStyle,
  onToggleTicket,
  onEscape,
  searchInputRef,
}: UseSafeShortcutsOptions): void {
  useEffect(() => {
    if (!enabled) {
      return;
    }

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.ctrlKey || event.metaKey || event.altKey) {
        return;
      }
      if (isEditableElement(event.target) || isEditableElement(document.activeElement)) {
        return;
      }

      const key = event.key;
      if (key === "j" || key === "J" || key === "ArrowDown") {
        if (rowCount > 0) {
          event.preventDefault();
          onSelectIndex(Math.min(rowCount - 1, Math.max(0, selectedIndex + 1)));
        }
        return;
      }

      if (key === "k" || key === "K" || key === "ArrowUp") {
        if (rowCount > 0) {
          event.preventDefault();
          onSelectIndex(Math.max(0, selectedIndex - 1));
        }
        return;
      }

      if (key === "/") {
        if (searchInputRef?.current) {
          event.preventDefault();
          searchInputRef.current.focus();
          searchInputRef.current.select();
        }
        return;
      }

      if (key === "t" || key === "T") {
        event.preventDefault();
        onToggleTicket();
        return;
      }

      if (key === "Escape" && onEscape) {
        event.preventDefault();
        onEscape();
        return;
      }

      const styleMatch = STYLE_PROFILES.find((item) => item.shortcut === key);
      if (styleMatch) {
        event.preventDefault();
        onSelectStyle(styleMatch.id);
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [
    enabled,
    rowCount,
    selectedIndex,
    onSelectIndex,
    onSelectStyle,
    onToggleTicket,
    onEscape,
    searchInputRef,
  ]);
}
