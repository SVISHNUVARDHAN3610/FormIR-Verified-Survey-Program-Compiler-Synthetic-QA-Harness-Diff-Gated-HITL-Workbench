const integer = new Intl.NumberFormat("en-US");
const decimal = new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 });

export const number = (value: number) => integer.format(value);
export const percentage = (value: number) => `${decimal.format(value)}%`;
export const signed = (value: number) => `${value > 0 ? "+" : ""}${decimal.format(value)}`;

export function label(value: string) {
  return value.replaceAll("_", " ");
}

export function cellLabel(id: string) {
  try {
    const [question, cut, row, code] = JSON.parse(id);
    return [question, cut, row === null ? null : `row ${row}`, `code ${code}`]
      .filter((part) => part !== null).join(" / ");
  } catch {
    return id;
  }
}
