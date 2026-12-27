import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "MarketMind AI — Phase 1 Market Data Foundation",
  description:
    "Algorithmic market-analysis and paper-trading platform for Delta Exchange India (BTCUSD & XAUTUSD perpetual futures).",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className="dark">
      <body className="min-h-screen antialiased">{children}</body>
    </html>
  );
}
