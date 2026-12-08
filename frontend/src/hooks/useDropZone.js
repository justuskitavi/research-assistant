import { useState } from "react";

const hasFiles = (e) => [...(e.dataTransfer?.types ?? [])].includes("Files");

export function useDropZone(onFiles) {
  const [dragging, setDragging] = useState(false);
  const props = {
    onDragOver: (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      setDragging(true);
    },
    onDragLeave: (e) => {
      if (!e.relatedTarget) setDragging(false);
    },
    onDrop: (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      setDragging(false);
      if (e.dataTransfer.files.length) onFiles(e.dataTransfer.files);
    },
  };
  return [dragging, props];
}