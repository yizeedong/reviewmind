import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "ReviewMind · 用自然语言问数",
  description:
    "输入一句业务问题，自动生成 SQL、执行、给出口径与结论。ReviewMind 前端。",
};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="zh-CN">
      <body className="min-h-full font-sans">{children}</body>
    </html>
  );
}
