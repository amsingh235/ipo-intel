export interface NavItem { href: string; label: string; icon: string; keywords?: string }
export interface NavGroup { group: string; items: NavItem[] }

export const NAV: NavGroup[] = [
  { group: "Home", items: [{ href: "/", label: "Overview Dashboard", icon: "LayoutDashboard" }] },
  { group: "Research", items: [
    { href: "/research/new", label: "Research New IPO", icon: "FilePlus2", keywords: "start run query" },
    { href: "/workspace", label: "Live Agent Workspace", icon: "Workflow", keywords: "runs agents" },
    { href: "/company", label: "Company Intelligence", icon: "Building2", keywords: "company ipo search" },
    { href: "/reports", label: "Research Reports", icon: "FileText" },
  ] },
  { group: "Markets", items: [
    { href: "/pipeline", label: "IPO Pipeline", icon: "CalendarClock", keywords: "upcoming current discover" },
    { href: "/history", label: "Historical IPO Database", icon: "Database", keywords: "table past" },
  ] },
  { group: "Analytics", items: [
    { href: "/predictions", label: "Prediction Centre", icon: "LineChart", keywords: "forecast" },
    { href: "/peers", label: "Peer Comparison", icon: "GitCompare" },
    { href: "/valuation", label: "Valuation Lab", icon: "Calculator" },
    { href: "/risk", label: "Risk Intelligence", icon: "ShieldAlert", keywords: "red flags" },
  ] },
  { group: "System", items: [
    { href: "/models", label: "Model Performance", icon: "Gauge", keywords: "backtest walk-forward" },
    { href: "/sources", label: "Data Sources", icon: "Library" },
    { href: "/settings", label: "Settings", icon: "Settings" },
  ] },
];
