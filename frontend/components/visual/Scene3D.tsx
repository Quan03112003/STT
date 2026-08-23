type SceneKind = "login" | "workspace" | "meeting" | "plan";

/** Sân khấu 3D nhẹ: ảnh đứng yên, chỉ ribbon/cube dùng transform (GPU). */
export function Scene3D({
  kind,
  className = "",
}: {
  kind: SceneKind;
  className?: string;
}) {
  return (
    <div className={`scene-3d scene-3d-${kind} ${className}`.trim()} aria-hidden="true">
      <div className="scene-3d-still" />
      <div className="scene-3d-mesh" />
      <span className="scene-ribbon r1" />
      <span className="scene-ribbon r2" />
      <span className="scene-ribbon r3" />
      <span className="scene-cube c1" />
      <span className="scene-cube c2" />
      <span className="scene-cube c3" />
      <span className="scene-ring" />
    </div>
  );
}
