// CampusFind Lost & Found filtering and detail helpers
export function filterListings(items, query, category) {
  const normalizedQuery = (query || "").trim().toLowerCase();
  return items.filter((item) => {
    const matchesText =
      item.title.toLowerCase().includes(normalizedQuery) ||
      item.location.toLowerCase().includes(normalizedQuery);
    const matchesCategory = category === "all" || item.category === category;
    return matchesText && matchesCategory;
  });
}

export function createReportPayload(type, title, category, location) {
  if (!title || !location) {
    throw new Error("Title and location are required.");
  }
  return {
    type,
    title: title.trim(),
    category,
    location: location.trim(),
    createdAt: new Date().toISOString(),
  };
}
