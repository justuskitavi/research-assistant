export const isPdf = (f) => f.type === "application/pdf" || /\.pdf$/i.test(f.name);

export function splitPdfs(files) {
  const all = [...files];
  return { pdfs: all.filter(isPdf), skipped: all.filter((f) => !isPdf(f)) };
}

export const fileToSource = (f) => ({
  title: f.name.replace(/\.[^.]+$/, ""),
  meta: `${Math.max(1, Math.round(f.size / 1024))} KB`,
  kind: "yours",
});

export const skippedNotice = (skipped) =>
  skipped.length ? `Skipped ${skipped.length} file${skipped.length > 1 ? "s" : ""} that ${skipped.length > 1 ? "aren’t" : "isn’t a"} PDF.` : null;