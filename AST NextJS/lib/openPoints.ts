/** What is still open in the cleaning of a table, made by the service (data_cleaning/notice.py). Shown wherever a figure is. */
export interface OpenPoints {
  name?: string; // of the table, when there can be several
  version: number;
  recipe: number | null;
  open: number;
  touching: number; // of these, on the columns the figure was made from
  columns: string[];
  points: { rule: string; column: string; count: number; text: string }[];
  failed: string[]; // checks that could not run
  notCleaned: string;
  stopped: boolean;
  who: string;
  strong: boolean;
  text: string;
}
