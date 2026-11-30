import type { Metadata } from 'next';
// Distinctive pairing: Fraunces, a high-contrast serif for the wordmark, and
// Archivo, a clean grotesk for everything else. Self-hosted from the repo
// (SCRUM-255) rather than downloaded from Google at build time; fonts.css
// defines --font-display and --font-sans.
import './fonts.css';
import './globals.css';

export const metadata: Metadata = {
  // The favicon, touch icon and link-preview image are the file-convention
  // routes next to this layout (`icon.png`, `apple-icon.png`,
  // `opengraph-image.png` — SCRUM-230); Next wires them up by filename.
  // `metadataBase` is what makes the preview URL absolute: without it Next
  // guesses from VERCEL_URL, which is the deployment's own hostname rather
  // than the domain a shared link actually carries.
  metadataBase: new URL('https://www.maihomme.com'),
  title: 'Maihomme',
  description: "Nigeria's distressed real estate marketplace",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en">
      <body className="min-h-screen bg-white font-sans text-ink-900 antialiased">{children}</body>
    </html>
  );
}
