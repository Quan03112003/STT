/**
 * Component UI dùng chung (nút, input, card...) — KHÔNG chứa logic nghiệp vụ.
 *
 * QUY ƯỚC: file PascalCase trùng tên component, export named (không dùng
 * `export default` cho component để đổi tên khi import không bị lệch).
 */

import type { ButtonHTMLAttributes } from "react";

import { cx } from "@/lib/utils";

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: "primary" | "secondary";
}

export function Button({ variant = "primary", className, ...props }: ButtonProps) {
  return <button className={cx("btn", `btn-${variant}`, className)} {...props} />;
}
