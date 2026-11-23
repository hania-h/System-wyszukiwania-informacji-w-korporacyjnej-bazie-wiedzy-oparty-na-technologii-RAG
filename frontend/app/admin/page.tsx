"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";

/** Dawny adres panelu: przekierowanie do widoku kolekcji. */
export default function AdminRedirect() {
  const router = useRouter();
  useEffect(() => { router.replace("/collections"); }, [router]);
  return null;
}
