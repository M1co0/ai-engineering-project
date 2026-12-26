import "./globals.css";

export const metadata = {
  title: "Palengke: weekly food price digest",
  description:
    "Weekly Philippine food price digest from Department of Agriculture daily prices.",
};

export default function RootLayout({ children }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
