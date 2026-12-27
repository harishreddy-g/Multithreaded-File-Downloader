const names = new Intl.Collator(undefined, {numeric:true, sensitivity:'base'});

export const dateOf = job => job.completed || job.created;
export const sizeOf = job => job.state === 'complete' ? job.outputSize : job.size;

function compare(order, a, b) {
  switch (order) {
    case 'oldest': return dateOf(a) - dateOf(b);
    case 'largest':
    case 'smallest': {
      const left = sizeOf(a), right = sizeOf(b);
      // Unknown lengths follow known sizes in either direction, including zero-byte files.
      if (left < 0 || right < 0) return Number(left < 0) - Number(right < 0);
      return order === 'largest' ? right-left : left-right;
    }
    case 'az': return names.compare(a.name,b.name);
    case 'za': return names.compare(b.name,a.name);
    case 'category': return names.compare(a.category,b.category) || names.compare(a.name,b.name);
    default: return dateOf(b) - dateOf(a);
  }
}

export function libraryView(jobs, {tab, category, query, order}) {
  const counts = {all:0};
  const results = [];
  const term = query.trim().toLowerCase();
  for (const job of jobs) {
    const status = ['queued','active','waiting','stopping'].includes(job.state) ? 'active' : job.state;
    if (tab !== 'all' && status !== tab) continue;
    if (term && !(job.name+' '+job.host).toLowerCase().includes(term)) continue;
    counts.all++;
    counts[job.category] = (counts[job.category] || 0) + 1;
    if (category === 'all' || job.category === category) results.push(job);
  }
  results.sort((a,b)=>compare(order,a,b) || dateOf(b)-dateOf(a) || a.id.localeCompare(b.id));
  return {counts,results};
}
