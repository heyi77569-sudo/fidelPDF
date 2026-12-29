import type { Metadata } from "next";
import "@fontsource-variable/inter";
import { SITE_URL } from "@/lib/i18n";
import "./globals.css";

export const metadata: Metadata = {
  metadataBase: new URL(SITE_URL),
  title: {
    default: "FidelPDF · Surgical Layout-Preserving PDF Translator",
    template: "%s | FidelPDF",
  },
  description:
    "Translate complex PDFs while preserving tables, numbers, stamps, scans, and original layouts. Live editable WYSIWYG canvas for the final 5%.",
  icons: {
    icon: "/logo.svg",
  },
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body>{children}</body>
    </html>
  );
}
