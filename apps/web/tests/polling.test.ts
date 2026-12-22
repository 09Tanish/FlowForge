import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiError } from "@/lib/api";
import { usePolling } from "@/lib/polling";

const everySecond = () => 1_000;
const never = () => null;

/** Requests that the test answers itself, in any order. */
function requests() {
  const open: { resolve: (value: string) => void; reject: (error: Error) => void }[] = [];
  const load = vi.fn(
    () => new Promise<string>((resolve, reject) => void open.push({ resolve, reject })),
  );
  const answer = (index: number, value: string | Error) =>
    act(async () => {
      if (value instanceof Error) open[index]?.reject(value);
      else open[index]?.resolve(value);
    });
  return { load, answer };
}
const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

beforeEach(() => void vi.useFakeTimers());
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

it("never lets an old answer replace a newer one", async () => {
  const { load, answer } = requests();
  const { result } = renderHook(() => usePolling(load, everySecond));
  act(() => void result.current.refresh());
  expect(load).toHaveBeenCalledTimes(2);
  await answer(1, "new");
  await answer(0, "old");
  expect(result.current.data).toBe("new");
  expect(result.current.refreshing).toBe(false);
  await pass(1_000); // The old answer didn't start a second series either.
  expect(load).toHaveBeenCalledTimes(3);
});

it("asks again only after an answer", async () => {
  const { load, answer } = requests();
  renderHook(() => usePolling(load, everySecond));
  await pass(10_000);
  expect(load).toHaveBeenCalledTimes(1);
  await answer(0, "first");
  await pass(999);
  expect(load).toHaveBeenCalledTimes(1);
  await pass(1);
  expect(load).toHaveBeenCalledTimes(2);
});

it("stops when there is nothing to wait for, and when the page is left", async () => {
  const finished = requests();
  renderHook(() => usePolling(finished.load, never));
  await finished.answer(0, "final");
  const left = requests();
  const { unmount } = renderHook(() => usePolling(left.load, everySecond));
  await left.answer(0, "first");
  unmount();
  await pass(60_000);
  expect(finished.load).toHaveBeenCalledTimes(1);
  expect(left.load).toHaveBeenCalledTimes(1);
});

it("keeps the data when a request fails, and tries again", async () => {
  const { load, answer } = requests();
  const { result } = renderHook(() => usePolling(load, everySecond));
  await answer(0, "data");
  await pass(1_000);
  await answer(1, new ApiError("unreachable", "No answer"));
  expect(result.current).toMatchObject({ data: "data", error: { kind: "unreachable" } });
  await pass(5_000);
  await answer(2, "newer");
  expect(result.current.data).toBe("newer");
  expect(result.current.error).toBeUndefined();
});

it("waits while nobody looks at the page", async () => {
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
  const { load, answer } = requests();
  renderHook(() => usePolling(load, everySecond));
  await answer(0, "data");
  await pass(60_000);
  expect(load).toHaveBeenCalledTimes(1);
  hidden.mockReturnValue(false);
  act(() => void document.dispatchEvent(new Event("visibilitychange")));
  expect(load).toHaveBeenCalledTimes(2);
});

it("starts again for something else, and ignores answers about the old", async () => {
  const [first, second] = [requests(), requests()];
  const { result, rerender } = renderHook(({ load }) => usePolling(load, never), {
    initialProps: { load: first.load },
  });
  rerender({ load: second.load });
  await second.answer(0, "second");
  await first.answer(0, "first");
  expect(result.current.data).toBe("second");
});
