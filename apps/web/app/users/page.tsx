import type { Metadata } from "next";
import { AdminOnly } from "@/components/admin-only";
import { UserList } from "@/components/user-list";

export const metadata: Metadata = { title: "Users" };

export default function UsersPage() {
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
      <header>
        <h1>Users</h1>
        <p className="text-muted mt-1">Who can sign in, and what they may do.</p>
      </header>
      <AdminOnly>
        <UserList />
      </AdminOnly>
    </div>
  );
}
