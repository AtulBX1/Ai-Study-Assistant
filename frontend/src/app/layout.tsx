import type { Metadata } from "next";
import localFont from "next/font/local";
import { AuthProvider } from "@/providers/auth-provider";
import { QueryProvider } from "@/providers/query-provider";
import { ThemeProvider } from "@/providers/theme-provider";
import { Toast } from "@/components/ui/toast";
import "pdfjs-dist/web/pdf_viewer.css";
import "katex/dist/katex.min.css";
import "./globals.css";

const sourceSans = localFont({
  src: [
    { path: "./fonts/SourceSans3-Regular.woff2", weight: "400", style: "normal" },
    { path: "./fonts/SourceSans3-Bold.woff2", weight: "700", style: "normal" },
  ],
  variable: "--font-source-sans",
  display: "swap",
});

export const metadata: Metadata = {
  title: "AI Study Assistant",
  description: "A syllabus-aligned assistant for learning from your course PDFs.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className={sourceSans.variable}>
        <QueryProvider>
          <ThemeProvider>
            <AuthProvider>
              {children}
              <Toast />
            </AuthProvider>
          </ThemeProvider>
        </QueryProvider>
      </body>
    </html>
  );
}
