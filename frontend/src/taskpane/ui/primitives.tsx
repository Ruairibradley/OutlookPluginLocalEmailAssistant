/**
 * primitives.tsx
 *
 * Thin wrappers around HTML elements that apply the op- CSS classes automatically, to keep styling consistent
 * and enables updating class names one place.
 * All interactive primitives spread their props so they accept standard HTML attributes without needed explicit
 * declarations for every event handler.
 */

import React from "react";


/**
 * cx: utility to build a className string from conditional parts.
 * Falsy values are filtered out, same idea as the clsx library.
 * e.g. cx("op-btn", isActive && "op-btnActive") => "op-btn op-btnActive"
 */
export function cx(...parts: Array<string | false | null | undefined>) {
  return parts.filter(Boolean).join(" ");
}


/**
 * Card: primary layout wrapper used throughout the add-in.
 * Renders a header row only if title, subtitle or right slot are provided,
 * so it works equally well with or without a header.
 */
export function Card(props: {
  title?: string;
  subtitle?: string;
  right?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <div className="op-card op-fit">
      {(props.title || props.subtitle || props.right) ? (
        <div className="op-cardHeader">
          <div>
            {props.title ? <div className="op-cardTitle">{props.title}</div> : null}
            {props.subtitle ? <div className="op-muted">{props.subtitle}</div> : null}
          </div>
          {props.right ? <div>{props.right}</div> : null}
        </div>
      ) : null}
      <div className="op-cardBody">{props.children}</div>
    </div>
  );
}


/**
 * Banner: contextual notice with a coloured left border.
 * Variants: "default" (neutral), "strong" (blue), "warn" (amber), "danger" (red).
 * Used for status messages, consent notices, errors and warnings.
 */
export function Banner(props: {
  variant?: "default" | "strong" | "warn" | "danger";
  title: string;
  children?: React.ReactNode;
}) {
  const v = props.variant || "default";
  return (
    <div
      className={cx(
        "op-banner",
        v === "strong" && "op-bannerStrong",
        v === "warn" && "op-bannerWarn",
        v === "danger" && "op-bannerDanger"
      )}
    >
      <div className="op-bannerTitle">{props.title}</div>
      {props.children ? <div className="op-bannerText">{props.children}</div> : null}
    </div>
  );
}


/**
 * Button with variant support. Spreads all HTML button attributes so onClick,
 * disabled etc. just work. Extra className is appended after the variant classes.
 * Variants: "default", "primary" (blue fill), "danger" (red), "ghost" (transparent).
 */
export function Button(
  props: React.ButtonHTMLAttributes<HTMLButtonElement> & {
    variant?: "default" | "primary" | "danger" | "ghost";
  }
) {
  const v = props.variant || "default";
  return (
    <button
      {...props}
      className={cx(
        "op-btn",
        v === "primary" && "op-btnPrimary",
        v === "danger" && "op-btnDanger",
        v === "ghost" && "op-btnGhost",
        props.className
      )}
    />
  );
}


/** Styled input, spreads HTML input attributes. */
export function Input(props: React.InputHTMLAttributes<HTMLInputElement>) {
  return <input {...props} className={cx("op-input", props.className)} />;
}

/** Styled select dropdown, spreads HTML select attributes. */
export function Select(props: React.SelectHTMLAttributes<HTMLSelectElement>) {
  return <select {...props} className={cx("op-select", props.className)} />;
}

/** Styled textarea, spreads HTML textarea attributes. */
export function Textarea(props: React.TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <textarea {...props} className={cx("op-textarea", props.className)} />;
}


// using a div rather than a semantic label
export function Label(props: { children: React.ReactNode }) {
  return <div className="op-label">{props.children}</div>;
}


/** Decorative spinner, aria-hidden so screen readers ignore it. */
export function Spinner() {
  return <div className="op-spinner" aria-hidden="true" />;
}


/**
 * ProgressBar: percent is clamped and rounded before applying as CSS width
 * so callers don't need to sanitise the value first.
 */
export function ProgressBar(props: { percent: number }) {
  const pct = Math.max(0, Math.min(100, Math.round(props.percent)));
  return (
    <div className="op-progressBar">
      <div className="op-progressFill" style={{ width: `${pct}%` }} />
    </div>
  );
}