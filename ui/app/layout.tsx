import type { Metadata } from "next";
import { DEFAULT_ENGINE_URL } from "@/lib/act";
import { EngineProvider } from "@/lib/engine";
import Shell from "@/components/Shell";
import "./globals.css";

export const dynamic = "force-dynamic"; // ENGINE_URL is read at run time, not baked into the build


export const metadata: Metadata = { title: "Command Center", description: "Plan, approve and measure work across your apps." };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  const engineUrl = process.env.ENGINE_URL ?? DEFAULT_ENGINE_URL;
  return (
    <html lang="en">
      <body>
        <EngineProvider engineUrl={engineUrl}>
          <Shell>{children}</Shell>
        </EngineProvider>
      </body>
    </html>
  );
}
