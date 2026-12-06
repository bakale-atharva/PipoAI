import { ClerkProvider, Show } from "@clerk/nextjs";
import type { Metadata } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import { Suspense } from "react";
import { Shell } from "@/components/Shell";
import { ThemeProvider } from "@/components/Theme";
import "./globals.css";

const geist = Geist({ variable: "--font-geist", subsets: ["latin"] });
const geistMono = Geist_Mono({ variable: "--font-geist-mono", subsets: ["latin"] });

export const metadata: Metadata = {
  title: "PipoAI Brain",
  description: "max's memory and the local model, live",
  robots: { index: false, follow: false },
};

// Clerk restyled to the tokens (DESIGN.md 9.23): square, hairline frame, no shadow.
const clerkAppearance = {
  variables: {
    colorBackground: "var(--background)",
    colorForeground: "var(--foreground)",
    colorPrimary: "var(--foreground)",
    colorPrimaryForeground: "var(--background)",
    colorMuted: "var(--muted)",
    colorMutedForeground: "var(--muted-foreground)",
    colorInput: "var(--popover)",
    colorInputForeground: "var(--foreground)",
    colorBorder: "var(--rule)",
    colorRing: "var(--ring)",
    colorDanger: "var(--destructive)",
    colorShadow: "transparent",
    colorModalBackdrop: "rgba(0,0,0,0.6)",
    borderRadius: "2px",
    fontFamily: "var(--font-geist), ui-sans-serif, system-ui, sans-serif",
  },
  elements: {
    cardBox: "shadow-none border border-rule rounded-none",
    card: "shadow-none",
    userButtonPopoverCard: "shadow-none border border-rule",
    avatarImage: "grayscale",
  },
};

function Booting() {
  return (
    <div className="grid min-h-screen place-items-center">
      <span className="signal-label">Waking the brain</span>
    </div>
  );
}

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" suppressHydrationWarning className={`${geist.variable} ${geistMono.variable} h-full antialiased`}>
      <body className="min-h-full">
        <ThemeProvider>
          {/* Cache Components: Clerk reads the request, so it streams in behind a boundary. */}
          <Suspense fallback={<Booting />}>
            <ClerkProvider appearance={clerkAppearance}>
              <Show when="signed-in">
                <Shell>{children}</Shell>
              </Show>
              <Show when="signed-out">{children}</Show>
            </ClerkProvider>
          </Suspense>
        </ThemeProvider>
      </body>
    </html>
  );
}
