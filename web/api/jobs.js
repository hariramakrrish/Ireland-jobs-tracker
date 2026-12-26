/**
 * Vercel Serverless Function — GET /api/jobs
 *
 * Returns the canonical job list straight from Supabase.
 * Replaces the dashboard's previous fetch('data/jobs.json') so status
 * changes show up the moment they're written, without a sync workflow.
 *
 * Env: SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY
 */
const { createClient } = require('@supabase/supabase-js');

// Statuses that never appear in the list. The rows stay in the table, so the
// INSERT-only daily sync never resurrects them.
//   Deleted           cleared with the dashboard's "Clear NLA" button
//   Archived          taken off the dashboard and out of its totals
//   Archived-Counted  taken off the list, but still counted in "Opportunities"
//                     (and in "New Today" if added today)
// Archived rows are backed up in web/data/archive/.
const COUNTED = 'Archived-Counted';
const HIDDEN  = `("Deleted","Archived","${COUNTED}")`;

module.exports = async function handler(req, res) {
  res.setHeader('Access-Control-Allow-Origin', '*');
  res.setHeader('Access-Control-Allow-Methods', 'GET, OPTIONS');
  res.setHeader('Access-Control-Allow-Headers', 'Content-Type');

  if (req.method === 'OPTIONS') return res.status(200).end();
  if (req.method !== 'GET') return res.status(405).json({ error: 'Method not allowed' });

  const supabaseUrl = process.env.SUPABASE_URL;
  const serviceKey  = process.env.SUPABASE_SERVICE_ROLE_KEY;
  if (!supabaseUrl || !serviceKey) {
    return res.status(500).json({
      error: 'Server misconfigured: SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY not set in Vercel env vars',
    });
  }

  const supabase = createClient(supabaseUrl, serviceKey, {
    auth: { persistSession: false, autoRefreshToken: false },
  });

  try {
    // ?id=<jobId> → that one job with every column, including its full
    // description (used by the dashboard's regenerate dialog and scripts).
    const id = req.query && req.query.id;
    if (id) {
      const { data, error } = await supabase
        .from('jobs').select('*').eq('id', id).neq('status', 'Deleted');
      if (error) return res.status(500).json({ error: error.message });
      return res.status(200).json(data || []);
    }

    // The list omits `description`: full JDs are ~90% of the payload (13 MB
    // for ~2.7k jobs on 2026-10-11), which pushed this function past its
    // time limit and blanked the dashboard. Fetch one job's JD via ?id=.
    const LIST_COLUMNS = 'id,num,category,title,company,location,source,posted,apply_url,' +
                         'resume,status,salary,notes,tailored,added,created_at,updated_at';

    // Page through ALL rows. PostgREST caps a single .select() at 1000 rows
    // by default, so once the table crosses 1000 jobs a plain select would
    // silently truncate — hiding jobs from the dashboard. We fetch in 1000-
    // row pages via .range() until a short page comes back.
    const PAGE = 1000;

    // These run alongside the list. If one fails the list is still served, just
    // without its header. The dashboard's "today" is the UTC date too.
    const archived = () => supabase
      .from('jobs')
      .select('id', { count: 'exact', head: true })
      .eq('status', COUNTED);
    const howMany = q => q.then(r => (r.error ? null : r.count), () => null);
    const countedArchived = howMany(archived());
    const countedToday    = howMany(archived().eq('added', new Date().toISOString().slice(0, 10)));

    let all = [];
    for (let from = 0; ; from += PAGE) {
      const { data, error } = await supabase
        .from('jobs')
        .select(LIST_COLUMNS)
        .not('status', 'in', HIDDEN)
        .order('num', { ascending: true })
        .range(from, from + PAGE - 1);
      if (error) {
        console.error('Supabase select error:', error);
        return res.status(500).json({ error: error.message });
      }
      all = all.concat(data || []);
      if (!data || data.length < PAGE) break;   // last page
    }

    // A header, because the body has to stay a plain array: scripts/live_jobs.py
    // and the daily snapshot read this endpoint too.
    const counted = await countedArchived;
    if (typeof counted === 'number') res.setHeader('X-Archived-Counted', String(counted));
    const addedToday = await countedToday;
    if (typeof addedToday === 'number') res.setHeader('X-Archived-Counted-Today', String(addedToday));

    // 10s edge cache with SWR so rapid status changes feel snappy without
    // hitting the DB on every request.
    res.setHeader('Cache-Control', 'public, s-maxage=10, stale-while-revalidate=30');
    return res.status(200).json(all);
  } catch (e) {
    console.error('Unexpected error in /api/jobs:', e);
    return res.status(500).json({ error: e.message || String(e) });
  }
};
