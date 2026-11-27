import { useEffect, useRef, useState } from "react";
import useAnalysisForm from "state/analysisStore";
import { useShallow } from "zustand/react/shallow";
import { postFetch } from "../../utils";

const isYearStart = (d) => d instanceof Date && d.getMonth() === 0 && d.getDate() === 1;
const isYearEnd = (d) => d instanceof Date && d.getMonth() === 11 && d.getDate() === 31;

// Popup for quickly setting the date range to one or more whole years.
// Only offers years the selected chat (or CSV) actually has messages in.
const YearPicker = () => {
  const {
    startDate,
    endDate,
    setStartDate,
    setEndDate,
    contactName,
    group,
    csv,
    csvFileName,
  } = useAnalysisForm(
    useShallow((s) => ({
      startDate: s.startDate,
      endDate: s.endDate,
      setStartDate: s.setStartDate,
      setEndDate: s.setEndDate,
      contactName: s.contactName,
      group: s.group,
      csv: s.csv,
      csvFileName: s.csvFileName,
    }))
  );

  const [open, setOpen] = useState(false);
  // { key, firstYear, lastYear } | { key, error } | null while loading
  const [range, setRange] = useState(null);
  const rootRef = useRef(null);

  const useCsv = csv && !group;
  const source = useCsv ? csvFileName : contactName;
  const sourceKey = `${useCsv ? "csv" : group ? "group" : "contact"}:${source}`;

  // Fetch the chat's year range when the popup opens (once per chat)
  useEffect(() => {
    if (!open || !source || range?.key === sourceKey) return;
    let cancelled = false;
    setRange(null);
    const args = useCsv
      ? { csv: "", "csv-file-path": csvFileName }
      : { name: contactName, ...(group ? { group: "" } : {}) };
    postFetch("get_chat_years", args)
      .then((res) => {
        if (cancelled) return;
        if (res?.errorMessage) setRange({ key: sourceKey, error: res.errorMessage });
        else setRange({ key: sourceKey, firstYear: res.firstYear, lastYear: res.lastYear });
      })
      .catch((err) => {
        if (!cancelled) setRange({ key: sourceKey, error: String(err) });
      });
    return () => {
      cancelled = true;
    };
  }, [open, source, sourceKey, range?.key, useCsv, csvFileName, contactName, group]);

  // Close on outside click / Escape
  useEffect(() => {
    if (!open) return;
    const onDown = (e) => {
      if (rootRef.current && !rootRef.current.contains(e.target)) setOpen(false);
    };
    const onKey = (e) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const selectedYears =
    isYearStart(startDate) && isYearEnd(endDate) && startDate.getFullYear() <= endDate.getFullYear()
      ? [startDate.getFullYear(), endDate.getFullYear()]
      : null;

  const selectYears = (a, b) => {
    setStartDate(new Date(Math.min(a, b), 0, 1));
    setEndDate(new Date(Math.max(a, b), 11, 31));
  };

  const clear = () => {
    setStartDate("");
    setEndDate("");
  };

  const onYearClick = (year, e) => {
    if (e.shiftKey && selectedYears) {
      const [lo, hi] = selectedYears;
      // extend from the far edge of the current selection to the clicked year
      selectYears(year < lo ? hi : lo, year);
    } else if (selectedYears && selectedYears[0] === year && selectedYears[1] === year) {
      clear();
    } else {
      selectYears(year, year);
      setOpen(false);
    }
  };

  const ready = range && range.key === sourceKey;
  const years = [];
  if (ready && range.firstYear && range.lastYear) {
    for (let y = range.lastYear; y >= range.firstYear; y--) years.push(y);
  }

  let body;
  if (!ready) body = <p className="m-0 text-xs text-slate-500">Loading…</p>;
  else if (range.error) body = <p className="m-0 text-xs text-red-600">{range.error}</p>;
  else if (years.length === 0) body = <p className="m-0 text-xs text-slate-500">No dated messages</p>;
  else
    body = (
      <div className="grid grid-cols-4 gap-1">
        {years.map((y) => {
          const active = selectedYears && y >= selectedYears[0] && y <= selectedYears[1];
          return (
            <button
              key={y}
              type="button"
              aria-pressed={!!active}
              onClick={(e) => onYearClick(y, e)}
              className={`rounded border px-2 py-1 text-xs ${
                active
                  ? "border-blue-600 bg-blue-600 text-white"
                  : "border-slate-300 bg-white text-slate-700 hover:bg-slate-100"
              }`}
            >
              {y}
            </button>
          );
        })}
      </div>
    );

  return (
    <div className="relative inline-block" ref={rootRef}>
      <button
        type="button"
        disabled={!source}
        title={source ? "Pick whole years" : "Choose a contact first"}
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        className="rounded border border-slate-300 bg-white px-3 py-2 text-sm text-slate-700 hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-50"
      >
        {selectedYears
          ? selectedYears[0] === selectedYears[1]
            ? selectedYears[0]
            : `${selectedYears[0]}–${selectedYears[1]}`
          : "Years"}{" "}
        ▾
      </button>
      {open && (
        <div
          role="dialog"
          aria-label="Select years"
          className="absolute left-0 z-20 mt-1 w-56 rounded border border-slate-200 bg-white p-2 shadow-lg"
        >
          {body}
          <div className="mt-2 flex items-center justify-between">
            <span className="text-[11px] text-slate-500">Shift-click for a range</span>
            <button
              type="button"
              onClick={() => {
                clear();
                setOpen(false);
              }}
              className="rounded px-2 py-0.5 text-xs text-slate-600 hover:bg-slate-100"
            >
              All time
            </button>
          </div>
        </div>
      )}
    </div>
  );
};

export default YearPicker;
