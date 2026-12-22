import Link from "next/link";

export default function NotFound() {
  return (
    <div>
      <h1>There is no page at this address</h1>
      <Link href="/" className="text-accent mt-3 inline-block underline">
        Go to the dashboard
      </Link>
    </div>
  );
}
