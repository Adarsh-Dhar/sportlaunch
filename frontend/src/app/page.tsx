import { redirect } from "next/navigation";
import { cookies } from "next/headers";

export default async function Home() {
  // Cheap probe: the session cookie presence decides; the API enforces auth.
  const jar = await cookies();
  if (!jar.get("session")) redirect("/login");
  redirect("/programmes");
}
