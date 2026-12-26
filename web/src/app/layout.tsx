import type { Metadata } from "next";
import "@fontsource-variable/plus-jakarta-sans";
import "@fontsource-variable/jetbrains-mono";
import "./globals.css";

export const metadata: Metadata = {
  title: "Twiggy Genie — Safe AI Food Ordering over MCP",
  description:
    "Order food across 6 Indian cities with code-enforced allergen, diet, budget, and confirmation guardrails over MCP.",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en">
      <body className="antialiased selection:bg-[#E85D04]/15 selection:text-[#1C1917]">
        {children}
      </body>
    </html>
  );
}
