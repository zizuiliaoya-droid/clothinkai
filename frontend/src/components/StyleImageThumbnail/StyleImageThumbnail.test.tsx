// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { StyleImageThumbnail } from "./StyleImageThumbnail";

afterEach(cleanup);

it("新图失败回退保留的旧主图，旧图也失败才显示占位，换图重新加载", () => {
  const { rerender } = render(<StyleImageThumbnail src="https://new/a.jpg" fallbackSrc="https://old/a.jpg" alt="测试款" emptyText />);
  fireEvent.error(screen.getByRole("img"));
  expect(screen.getByRole("img").getAttribute("src")).toBe("https://old/a.jpg");
  expect(screen.getByTitle("新图片加载失败，显示保留的旧主图")).toBeTruthy();
  fireEvent.error(screen.getByRole("img"));
  expect(screen.getByLabelText("测试款暂无主图")).toBeTruthy();
  rerender(<StyleImageThumbnail src="https://next/a.jpg" fallbackSrc="https://old/a.jpg" alt="测试款" />);
  expect(screen.getByRole("img").getAttribute("src")).toBe("https://next/a.jpg");
});

it.each(["https://signed.example/upload-a.jpg", "https://original.example/a.jpg"])(
  "连续新外链失败仍显示保留的旧主图 %s", (retainedSrc) => {
    const { rerender } = render(<StyleImageThumbnail src="https://unavailable.example/b.jpg" fallbackSrc={retainedSrc} alt="连续替换" />);
    fireEvent.error(screen.getByRole("img"));
    expect(screen.getByRole("img").getAttribute("src")).toBe(retainedSrc);
    rerender(<StyleImageThumbnail src="https://unavailable.example/c.jpg" fallbackSrc={retainedSrc} alt="连续替换" />);
    expect(screen.getByRole("img").getAttribute("src")).toBe("https://unavailable.example/c.jpg");
    fireEvent.error(screen.getByRole("img"));
    expect(screen.getByRole("img").getAttribute("src")).toBe(retainedSrc);
    expect(screen.getByTitle("新图片加载失败，显示保留的旧主图")).toBeTruthy();
  }
);
