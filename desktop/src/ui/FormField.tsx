import {
  cloneElement,
  isValidElement,
  useId,
  type ReactElement,
  type ReactNode,
} from "react";

export type FormFieldLayout = "stacked" | "compact";

export interface FormFieldControlProps {
  id: string;
  "aria-describedby"?: string;
  "aria-invalid"?: true;
}

export interface FormFieldProps {
  /** Persistent visible label linked to the form control via `htmlFor`. */
  label: ReactNode;
  /** Layout density: `stacked` (dialogs/forms) or `compact` (narrow docked panes). */
  layout?: FormFieldLayout;
  /** Optional explicit control ID; defaults to a deterministic `useId()` value. */
  id?: string;
  /** Optional helper text linked via `aria-describedby`. */
  hint?: ReactNode;
  /** Optional status text linked via `aria-describedby`. */
  status?: ReactNode;
  /** Optional error message rendered with `role="alert"` and linked via `aria-describedby` + `aria-invalid="true"`. */
  error?: ReactNode;
  /** Additional IDs to append to `aria-describedby`. */
  describedBy?: string;
  /** Optional class name on the outer field wrapper. */
  className?: string;
  /** Optional class name on the `<label>` element. */
  labelClassName?: string;
  /** Optional class name on the hint element. */
  hintClassName?: string;
  /** Optional class name on the status element. */
  statusClassName?: string;
  /** Optional class name on the error element. */
  errorClassName?: string;
  /** Optional `data-testid` on the outer wrapper. */
  testId?: string;
  /** Optional `data-testid` on the hint element. */
  hintTestId?: string;
  /** Optional `data-testid` on the status element. */
  statusTestId?: string;
  /** Optional `data-testid` on the error element. */
  errorTestId?: string;
  /**
   * Native form control (`<input>`, `<textarea>`, `<select>`) or a render function
   * receiving `{ id, "aria-describedby", "aria-invalid" }` for inline/composite rows.
   */
  children: ReactElement | ((controlProps: FormFieldControlProps) => ReactNode);
}

function hasContent(node: ReactNode): boolean {
  return node !== undefined && node !== null && node !== false && node !== "";
}

export function FormField({
  label,
  layout = "stacked",
  id,
  hint,
  status,
  error,
  describedBy,
  className = "",
  labelClassName = "",
  hintClassName = "",
  statusClassName = "",
  errorClassName = "",
  testId,
  hintTestId,
  statusTestId,
  errorTestId,
  children,
}: FormFieldProps) {
  const generatedId = useId();
  const controlId = id ?? generatedId;

  const showHint = hasContent(hint);
  const showStatus = hasContent(status);
  const showError = hasContent(error);

  const hintId = showHint ? `${controlId}-hint` : undefined;
  const statusId = showStatus ? `${controlId}-status` : undefined;
  const errorId = showError ? `${controlId}-error` : undefined;

  const describedByValue =
    [hintId, statusId, errorId, describedBy].filter(Boolean).join(" ") || undefined;

  const controlProps: FormFieldControlProps = {
    id: controlId,
    ...(describedByValue ? { "aria-describedby": describedByValue } : {}),
    ...(showError ? { "aria-invalid": true as const } : {}),
  };

  let renderedControl: ReactNode;
  if (typeof children === "function") {
    renderedControl = children(controlProps);
  } else if (isValidElement<Record<string, unknown>>(children)) {
    const existingDescribedBy =
      typeof children.props["aria-describedby"] === "string"
        ? children.props["aria-describedby"]
        : undefined;
    const mergedDescribedBy =
      [existingDescribedBy, describedByValue].filter(Boolean).join(" ") || undefined;

    renderedControl = cloneElement(children, {
      id: controlId,
      ...(mergedDescribedBy ? { "aria-describedby": mergedDescribedBy } : {}),
      ...(showError ? { "aria-invalid": true } : {}),
    });
  } else {
    renderedControl = children;
  }

  const wrapperClasses = [
    "rl-field",
    layout === "compact" ? "rl-field--compact" : "rl-field--stacked",
    showError ? "rl-field--invalid" : "",
    className,
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div
      className={wrapperClasses}
      data-layout={layout}
      data-invalid={showError ? "true" : undefined}
      data-testid={testId}
    >
      <label
        htmlFor={controlId}
        className={["rl-field-label", labelClassName].filter(Boolean).join(" ")}
      >
        {label}
      </label>
      <div className="rl-field-control">{renderedControl}</div>
      {showHint ? (
        <p
          id={hintId}
          className={["rl-field-hint", hintClassName].filter(Boolean).join(" ")}
          data-testid={hintTestId}
        >
          {hint}
        </p>
      ) : null}
      {showStatus ? (
        <p
          id={statusId}
          className={["rl-field-status", statusClassName].filter(Boolean).join(" ")}
          data-testid={statusTestId}
        >
          {status}
        </p>
      ) : null}
      {showError ? (
        <p
          id={errorId}
          className={["rl-field-error", errorClassName].filter(Boolean).join(" ")}
          role="alert"
          aria-atomic="true"
          data-testid={errorTestId}
        >
          {error}
        </p>
      ) : null}
    </div>
  );
}
