import { createClient } from "@supabase/supabase-js";

// The project's address and publishable key are public; Supabase checks sign-ins
export const supabase = createClient(
  import.meta.env.VITE_SUPABASE_URL as string,
  import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY as string,
);
