/**
 * Saving a file the browser already holds. Every download (the data
 * exports, the tool tables' CSVs) goes through saveBlob rather than
 * repeating the anchor-and-object-URL steps; docs/DATA_EXPORTS.md §5.4.
 */

export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

/** The filename a response's Content-Disposition names, else `fallback`. */
export function filenameFrom(res: Response, fallback: string): string {
  return (
    res.headers.get("Content-Disposition")?.match(/filename="([^"]+)"/)?.[1] ||
    fallback
  );
}
