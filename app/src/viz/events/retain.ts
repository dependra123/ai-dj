/** Filter an array in place, so per-frame housekeeping makes no new ones. */
export function retain<T>(items: T[], keep: (item: T) => boolean): void {
  let kept = 0
  for (const item of items) if (keep(item)) items[kept++] = item
  items.length = kept
}
