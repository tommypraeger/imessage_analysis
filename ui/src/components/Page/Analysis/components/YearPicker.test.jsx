import { fireEvent, render, screen } from "@testing-library/react";
import { vi } from "vitest";
import useAnalysisForm from "state/analysisStore";
import YearPicker from "./YearPicker";

vi.mock("../../utils", () => ({
  postFetch: vi.fn(() => Promise.resolve({ firstYear: 2020, lastYear: 2024 })),
}));
import { postFetch } from "../../utils";

const range = () => {
  const { startDate, endDate } = useAnalysisForm.getState();
  return [startDate, endDate];
};

const openPicker = async () => {
  fireEvent.click(screen.getByRole("button", { name: /years|\d{4}/i }));
  await screen.findByRole("button", { name: "2022" });
};

beforeEach(() => {
  postFetch.mockClear();
  useAnalysisForm.setState({
    startDate: "",
    endDate: "",
    contactName: "Friend",
    group: false,
    csv: false,
  });
});

test("is disabled until a contact is chosen", () => {
  useAnalysisForm.setState({ contactName: "" });
  render(<YearPicker />);
  expect(screen.getByRole("button", { name: /years/i })).toBeDisabled();
});

test("popup is hidden until opened and only shows the chat's years", async () => {
  render(<YearPicker />);
  expect(screen.queryByRole("dialog")).toBeNull();
  await openPicker();
  expect(postFetch).toHaveBeenCalledWith("get_chat_years", { name: "Friend" });
  expect(screen.getByRole("button", { name: "2020" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "2024" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "2019" })).toBeNull();
  expect(screen.queryByRole("button", { name: "2025" })).toBeNull();
});

test("clicking a year selects it and closes the popup", async () => {
  render(<YearPicker />);
  await openPicker();
  fireEvent.click(screen.getByRole("button", { name: "2023" }));
  expect(range()).toEqual([new Date(2023, 0, 1), new Date(2023, 11, 31)]);
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.getByRole("button", { name: /2023/ })).toBeInTheDocument();
});

test("shift-click extends to multiple years", async () => {
  render(<YearPicker />);
  await openPicker();
  fireEvent.click(screen.getByRole("button", { name: "2021" }));
  await openPicker();
  fireEvent.click(screen.getByRole("button", { name: "2023" }), { shiftKey: true });
  expect(range()).toEqual([new Date(2021, 0, 1), new Date(2023, 11, 31)]);
  expect(screen.getByRole("dialog")).toBeInTheDocument();
});

test("All time clears the range", async () => {
  useAnalysisForm.setState({ startDate: new Date(2022, 0, 1), endDate: new Date(2022, 11, 31) });
  render(<YearPicker />);
  await openPicker();
  fireEvent.click(screen.getByRole("button", { name: "All time" }));
  expect(range()).toEqual(["", ""]);
});
