-- Apricot Digital ERP: Supabase (PostgreSQL) schema
-- Generated from backend/app/store.py by backend/scripts/gen_schema.py. Do not edit by hand.
-- Paste into Supabase > SQL Editor > Run. Safe to re-run.
-- Row level security is switched on with no policies: only the backend's service key can read or write.

create table if not exists businesses (
  id text primary key,
  business_name text,
  business_role text,
  size_mode text,
  currency text,
  is_trial_mode boolean,
  is_verified boolean,
  founders_count integer,
  ntn text,
  strn text,
  address text,
  phone text,
  sales_tax_enabled boolean,
  default_tax_rate numeric,
  uses_bom boolean,
  fbr_pos_id text,
  whatsapp text,
  whatsapp_secret text,
  block_overdue_days integer,
  sector text,
  ui_mode text,
  logo text,
  bank_details text,
  invoice_footer text,
  setup_hidden boolean,
  pay_link text,
  lpg_basis text,
  business_kind text,
  invoice_style text,
  created_at timestamptz
);
alter table businesses add column if not exists business_name text;
alter table businesses add column if not exists business_role text;
alter table businesses add column if not exists size_mode text;
alter table businesses add column if not exists currency text;
alter table businesses add column if not exists is_trial_mode boolean;
alter table businesses add column if not exists is_verified boolean;
alter table businesses add column if not exists founders_count integer;
alter table businesses add column if not exists ntn text;
alter table businesses add column if not exists strn text;
alter table businesses add column if not exists address text;
alter table businesses add column if not exists phone text;
alter table businesses add column if not exists sales_tax_enabled boolean;
alter table businesses add column if not exists default_tax_rate numeric;
alter table businesses add column if not exists uses_bom boolean;
alter table businesses add column if not exists fbr_pos_id text;
alter table businesses add column if not exists whatsapp text;
alter table businesses add column if not exists whatsapp_secret text;
alter table businesses add column if not exists block_overdue_days integer;
alter table businesses add column if not exists sector text;
alter table businesses add column if not exists ui_mode text;
alter table businesses add column if not exists logo text;
alter table businesses add column if not exists bank_details text;
alter table businesses add column if not exists invoice_footer text;
alter table businesses add column if not exists setup_hidden boolean;
alter table businesses add column if not exists pay_link text;
alter table businesses add column if not exists lpg_basis text;
alter table businesses add column if not exists business_kind text;
alter table businesses add column if not exists invoice_style text;
alter table businesses add column if not exists created_at timestamptz;
alter table businesses enable row level security;

create table if not exists users (
  id text primary key,
  business_id text,
  auth_user_id text,
  full_name text,
  email text,
  role text,
  job_title text,
  password_hash text,
  pin_hash text,
  can_view_ceo_vault boolean,
  active boolean,
  party_id text,
  phone text,
  created_at timestamptz
);
alter table users add column if not exists business_id text;
alter table users add column if not exists auth_user_id text;
alter table users add column if not exists full_name text;
alter table users add column if not exists email text;
alter table users add column if not exists role text;
alter table users add column if not exists job_title text;
alter table users add column if not exists password_hash text;
alter table users add column if not exists pin_hash text;
alter table users add column if not exists can_view_ceo_vault boolean;
alter table users add column if not exists active boolean;
alter table users add column if not exists party_id text;
alter table users add column if not exists phone text;
alter table users add column if not exists created_at timestamptz;
alter table users enable row level security;

create table if not exists parties (
  id text primary key,
  business_id text,
  party_type text,
  name text,
  location text,
  phone text,
  email text,
  credit_days integer,
  credit_limit numeric,
  ntn text,
  strn text,
  address text,
  archived boolean,
  created_at timestamptz
);
alter table parties add column if not exists business_id text;
alter table parties add column if not exists party_type text;
alter table parties add column if not exists name text;
alter table parties add column if not exists location text;
alter table parties add column if not exists phone text;
alter table parties add column if not exists email text;
alter table parties add column if not exists credit_days integer;
alter table parties add column if not exists credit_limit numeric;
alter table parties add column if not exists ntn text;
alter table parties add column if not exists strn text;
alter table parties add column if not exists address text;
alter table parties add column if not exists archived boolean;
alter table parties add column if not exists created_at timestamptz;
alter table parties enable row level security;

create table if not exists products (
  id text primary key,
  business_id text,
  product_type text,
  name text,
  brand_company text,
  unit text,
  current_stock numeric,
  moq_threshold numeric,
  cost_price numeric,
  sale_price numeric,
  tax_rate numeric,
  warehouse_rack text,
  last_order_date timestamptz,
  last_order_rate numeric,
  last_order_qty numeric,
  last_supplier_name text,
  barcode text,
  lead_days integer,
  conversion_cost numeric,
  archived boolean,
  created_at timestamptz
);
alter table products add column if not exists business_id text;
alter table products add column if not exists product_type text;
alter table products add column if not exists name text;
alter table products add column if not exists brand_company text;
alter table products add column if not exists unit text;
alter table products add column if not exists current_stock numeric;
alter table products add column if not exists moq_threshold numeric;
alter table products add column if not exists cost_price numeric;
alter table products add column if not exists sale_price numeric;
alter table products add column if not exists tax_rate numeric;
alter table products add column if not exists warehouse_rack text;
alter table products add column if not exists last_order_date timestamptz;
alter table products add column if not exists last_order_rate numeric;
alter table products add column if not exists last_order_qty numeric;
alter table products add column if not exists last_supplier_name text;
alter table products add column if not exists barcode text;
alter table products add column if not exists lead_days integer;
alter table products add column if not exists conversion_cost numeric;
alter table products add column if not exists archived boolean;
alter table products add column if not exists created_at timestamptz;
alter table products enable row level security;

create table if not exists orders (
  id text primary key,
  business_id text,
  order_number text,
  order_type text,
  party_id text,
  partner_name text,
  partner_location text,
  batch_serial_number text,
  total_weight numeric,
  logistics_type text,
  logistics_cost numeric,
  subtotal numeric,
  tax_total numeric,
  grand_total numeric,
  amount_paid numeric,
  payment_method text,
  due_date date,
  eta_date date,
  received_date date,
  status text,
  fbr_invoice_number text,
  pay_link text,
  created_by text,
  created_at timestamptz
);
alter table orders add column if not exists business_id text;
alter table orders add column if not exists order_number text;
alter table orders add column if not exists order_type text;
alter table orders add column if not exists party_id text;
alter table orders add column if not exists partner_name text;
alter table orders add column if not exists partner_location text;
alter table orders add column if not exists batch_serial_number text;
alter table orders add column if not exists total_weight numeric;
alter table orders add column if not exists logistics_type text;
alter table orders add column if not exists logistics_cost numeric;
alter table orders add column if not exists subtotal numeric;
alter table orders add column if not exists tax_total numeric;
alter table orders add column if not exists grand_total numeric;
alter table orders add column if not exists amount_paid numeric;
alter table orders add column if not exists payment_method text;
alter table orders add column if not exists due_date date;
alter table orders add column if not exists eta_date date;
alter table orders add column if not exists received_date date;
alter table orders add column if not exists status text;
alter table orders add column if not exists fbr_invoice_number text;
alter table orders add column if not exists pay_link text;
alter table orders add column if not exists created_by text;
alter table orders add column if not exists created_at timestamptz;
alter table orders enable row level security;

create table if not exists order_items (
  id text primary key,
  business_id text,
  order_id text,
  product_id text,
  product_name text,
  quantity numeric,
  unit_price numeric,
  unit_cost numeric,
  line_total numeric,
  tax_rate numeric,
  tax_amount numeric,
  source_batch text,
  received_qty numeric,
  cyl_out numeric,
  cyl_back numeric,
  cyl_size numeric,
  kg_gross numeric,
  kg_tare numeric,
  kg_back numeric,
  created_at timestamptz
);
alter table order_items add column if not exists business_id text;
alter table order_items add column if not exists order_id text;
alter table order_items add column if not exists product_id text;
alter table order_items add column if not exists product_name text;
alter table order_items add column if not exists quantity numeric;
alter table order_items add column if not exists unit_price numeric;
alter table order_items add column if not exists unit_cost numeric;
alter table order_items add column if not exists line_total numeric;
alter table order_items add column if not exists tax_rate numeric;
alter table order_items add column if not exists tax_amount numeric;
alter table order_items add column if not exists source_batch text;
alter table order_items add column if not exists received_qty numeric;
alter table order_items add column if not exists cyl_out numeric;
alter table order_items add column if not exists cyl_back numeric;
alter table order_items add column if not exists cyl_size numeric;
alter table order_items add column if not exists kg_gross numeric;
alter table order_items add column if not exists kg_tare numeric;
alter table order_items add column if not exists kg_back numeric;
alter table order_items add column if not exists created_at timestamptz;
alter table order_items enable row level security;

create table if not exists payments (
  id text primary key,
  business_id text,
  order_id text,
  bill_id text,
  direction text,
  amount numeric,
  method text,
  note text,
  created_at timestamptz
);
alter table payments add column if not exists business_id text;
alter table payments add column if not exists order_id text;
alter table payments add column if not exists bill_id text;
alter table payments add column if not exists direction text;
alter table payments add column if not exists amount numeric;
alter table payments add column if not exists method text;
alter table payments add column if not exists note text;
alter table payments add column if not exists created_at timestamptz;
alter table payments enable row level security;

create table if not exists stock_movements (
  id text primary key,
  business_id text,
  product_id text,
  movement_type text,
  quantity numeric,
  batch_serial_number text,
  order_id text,
  run_id text,
  warehouse_id text,
  note text,
  created_by text,
  created_at timestamptz
);
alter table stock_movements add column if not exists business_id text;
alter table stock_movements add column if not exists product_id text;
alter table stock_movements add column if not exists movement_type text;
alter table stock_movements add column if not exists quantity numeric;
alter table stock_movements add column if not exists batch_serial_number text;
alter table stock_movements add column if not exists order_id text;
alter table stock_movements add column if not exists run_id text;
alter table stock_movements add column if not exists warehouse_id text;
alter table stock_movements add column if not exists note text;
alter table stock_movements add column if not exists created_by text;
alter table stock_movements add column if not exists created_at timestamptz;
alter table stock_movements enable row level security;

create table if not exists fixed_expenses (
  id text primary key,
  business_id text,
  category text,
  amount numeric,
  units_consumed numeric,
  billing_month date,
  uploaded_by text,
  is_flagged_by_ai boolean,
  created_at timestamptz
);
alter table fixed_expenses add column if not exists business_id text;
alter table fixed_expenses add column if not exists category text;
alter table fixed_expenses add column if not exists amount numeric;
alter table fixed_expenses add column if not exists units_consumed numeric;
alter table fixed_expenses add column if not exists billing_month date;
alter table fixed_expenses add column if not exists uploaded_by text;
alter table fixed_expenses add column if not exists is_flagged_by_ai boolean;
alter table fixed_expenses add column if not exists created_at timestamptz;
alter table fixed_expenses enable row level security;

create table if not exists ai_agent_logs (
  id text primary key,
  business_id text,
  agent_name text,
  department text,
  severity text,
  title text,
  action_taken_or_finding text,
  status text,
  related_order_id text,
  dedupe_key text,
  created_at timestamptz
);
alter table ai_agent_logs add column if not exists business_id text;
alter table ai_agent_logs add column if not exists agent_name text;
alter table ai_agent_logs add column if not exists department text;
alter table ai_agent_logs add column if not exists severity text;
alter table ai_agent_logs add column if not exists title text;
alter table ai_agent_logs add column if not exists action_taken_or_finding text;
alter table ai_agent_logs add column if not exists status text;
alter table ai_agent_logs add column if not exists related_order_id text;
alter table ai_agent_logs add column if not exists dedupe_key text;
alter table ai_agent_logs add column if not exists created_at timestamptz;
alter table ai_agent_logs enable row level security;

create table if not exists audit_trail (
  id text primary key,
  business_id text,
  user_id text,
  action text,
  entity text,
  entity_id text,
  detail text,
  created_at timestamptz
);
alter table audit_trail add column if not exists business_id text;
alter table audit_trail add column if not exists user_id text;
alter table audit_trail add column if not exists action text;
alter table audit_trail add column if not exists entity text;
alter table audit_trail add column if not exists entity_id text;
alter table audit_trail add column if not exists detail text;
alter table audit_trail add column if not exists created_at timestamptz;
alter table audit_trail enable row level security;

create table if not exists issue_reports (
  id text primary key,
  business_id text,
  user_id text,
  user_name text,
  category text,
  subject text,
  body text,
  phone text,
  include_diag boolean,
  sent boolean,
  portal_status text,
  reply text,
  created_at timestamptz
);
alter table issue_reports add column if not exists business_id text;
alter table issue_reports add column if not exists user_id text;
alter table issue_reports add column if not exists user_name text;
alter table issue_reports add column if not exists category text;
alter table issue_reports add column if not exists subject text;
alter table issue_reports add column if not exists body text;
alter table issue_reports add column if not exists phone text;
alter table issue_reports add column if not exists include_diag boolean;
alter table issue_reports add column if not exists sent boolean;
alter table issue_reports add column if not exists portal_status text;
alter table issue_reports add column if not exists reply text;
alter table issue_reports add column if not exists created_at timestamptz;
alter table issue_reports enable row level security;

create table if not exists app_errors (
  id text primary key,
  business_id text,
  source text,
  message text,
  stack text,
  context text,
  status text,
  created_at timestamptz
);
alter table app_errors add column if not exists business_id text;
alter table app_errors add column if not exists source text;
alter table app_errors add column if not exists message text;
alter table app_errors add column if not exists stack text;
alter table app_errors add column if not exists context text;
alter table app_errors add column if not exists status text;
alter table app_errors add column if not exists created_at timestamptz;
alter table app_errors enable row level security;

create table if not exists bom_items (
  id text primary key,
  business_id text,
  finished_product_id text,
  raw_product_id text,
  qty_per_unit numeric,
  allowance_pct numeric,
  created_at timestamptz
);
alter table bom_items add column if not exists business_id text;
alter table bom_items add column if not exists finished_product_id text;
alter table bom_items add column if not exists raw_product_id text;
alter table bom_items add column if not exists qty_per_unit numeric;
alter table bom_items add column if not exists allowance_pct numeric;
alter table bom_items add column if not exists created_at timestamptz;
alter table bom_items enable row level security;

create table if not exists production_runs (
  id text primary key,
  business_id text,
  finished_product_id text,
  quantity numeric,
  batch_serial_number text,
  details text,
  created_by text,
  created_at timestamptz
);
alter table production_runs add column if not exists business_id text;
alter table production_runs add column if not exists finished_product_id text;
alter table production_runs add column if not exists quantity numeric;
alter table production_runs add column if not exists batch_serial_number text;
alter table production_runs add column if not exists details text;
alter table production_runs add column if not exists created_by text;
alter table production_runs add column if not exists created_at timestamptz;
alter table production_runs enable row level security;

create table if not exists credit_notes (
  id text primary key,
  business_id text,
  note_number text,
  note_type text,
  order_id text,
  reason text,
  body text,
  items text,
  subtotal numeric,
  tax_total numeric,
  total numeric,
  restock boolean,
  status text,
  created_by text,
  created_at timestamptz
);
alter table credit_notes add column if not exists business_id text;
alter table credit_notes add column if not exists note_number text;
alter table credit_notes add column if not exists note_type text;
alter table credit_notes add column if not exists order_id text;
alter table credit_notes add column if not exists reason text;
alter table credit_notes add column if not exists body text;
alter table credit_notes add column if not exists items text;
alter table credit_notes add column if not exists subtotal numeric;
alter table credit_notes add column if not exists tax_total numeric;
alter table credit_notes add column if not exists total numeric;
alter table credit_notes add column if not exists restock boolean;
alter table credit_notes add column if not exists status text;
alter table credit_notes add column if not exists created_by text;
alter table credit_notes add column if not exists created_at timestamptz;
alter table credit_notes enable row level security;

create table if not exists mail_accounts (
  id text primary key,
  business_id text,
  user_id text,
  address text,
  label text,
  provider text,
  username text,
  secret text,
  imap_host text,
  imap_port integer,
  imap_ssl boolean,
  smtp_host text,
  smtp_port integer,
  smtp_security text,
  auth text,
  active boolean,
  last_sync text,
  last_error text,
  created_at timestamptz
);
alter table mail_accounts add column if not exists business_id text;
alter table mail_accounts add column if not exists user_id text;
alter table mail_accounts add column if not exists address text;
alter table mail_accounts add column if not exists label text;
alter table mail_accounts add column if not exists provider text;
alter table mail_accounts add column if not exists username text;
alter table mail_accounts add column if not exists secret text;
alter table mail_accounts add column if not exists imap_host text;
alter table mail_accounts add column if not exists imap_port integer;
alter table mail_accounts add column if not exists imap_ssl boolean;
alter table mail_accounts add column if not exists smtp_host text;
alter table mail_accounts add column if not exists smtp_port integer;
alter table mail_accounts add column if not exists smtp_security text;
alter table mail_accounts add column if not exists auth text;
alter table mail_accounts add column if not exists active boolean;
alter table mail_accounts add column if not exists last_sync text;
alter table mail_accounts add column if not exists last_error text;
alter table mail_accounts add column if not exists created_at timestamptz;
alter table mail_accounts enable row level security;

create table if not exists mail_messages (
  id text primary key,
  business_id text,
  account_id text,
  user_id text,
  folder text,
  uid text,
  message_id text,
  subject text,
  from_name text,
  from_addr text,
  to_addr text,
  cc text,
  reply_to text,
  refs text,
  sent_at text,
  snippet text,
  body_text text,
  body_html text,
  has_attach boolean,
  attach_names text,
  is_read boolean,
  is_starred boolean,
  hidden boolean,
  created_at timestamptz
);
alter table mail_messages add column if not exists business_id text;
alter table mail_messages add column if not exists account_id text;
alter table mail_messages add column if not exists user_id text;
alter table mail_messages add column if not exists folder text;
alter table mail_messages add column if not exists uid text;
alter table mail_messages add column if not exists message_id text;
alter table mail_messages add column if not exists subject text;
alter table mail_messages add column if not exists from_name text;
alter table mail_messages add column if not exists from_addr text;
alter table mail_messages add column if not exists to_addr text;
alter table mail_messages add column if not exists cc text;
alter table mail_messages add column if not exists reply_to text;
alter table mail_messages add column if not exists refs text;
alter table mail_messages add column if not exists sent_at text;
alter table mail_messages add column if not exists snippet text;
alter table mail_messages add column if not exists body_text text;
alter table mail_messages add column if not exists body_html text;
alter table mail_messages add column if not exists has_attach boolean;
alter table mail_messages add column if not exists attach_names text;
alter table mail_messages add column if not exists is_read boolean;
alter table mail_messages add column if not exists is_starred boolean;
alter table mail_messages add column if not exists hidden boolean;
alter table mail_messages add column if not exists created_at timestamptz;
alter table mail_messages enable row level security;

create table if not exists browser_bookmarks (
  id text primary key,
  business_id text,
  user_id text,
  title text,
  url text,
  created_at timestamptz
);
alter table browser_bookmarks add column if not exists business_id text;
alter table browser_bookmarks add column if not exists user_id text;
alter table browser_bookmarks add column if not exists title text;
alter table browser_bookmarks add column if not exists url text;
alter table browser_bookmarks add column if not exists created_at timestamptz;
alter table browser_bookmarks enable row level security;

create table if not exists invoice_fonts (
  id text primary key,
  business_id text,
  name text,
  data text,
  created_at timestamptz
);
alter table invoice_fonts add column if not exists business_id text;
alter table invoice_fonts add column if not exists name text;
alter table invoice_fonts add column if not exists data text;
alter table invoice_fonts add column if not exists created_at timestamptz;
alter table invoice_fonts enable row level security;

create table if not exists lpg_rates (
  id text primary key,
  business_id text,
  product_id text,
  product_name text,
  rate numeric,
  cost numeric,
  day text,
  set_by text,
  note text,
  created_at timestamptz
);
alter table lpg_rates add column if not exists business_id text;
alter table lpg_rates add column if not exists product_id text;
alter table lpg_rates add column if not exists product_name text;
alter table lpg_rates add column if not exists rate numeric;
alter table lpg_rates add column if not exists cost numeric;
alter table lpg_rates add column if not exists day text;
alter table lpg_rates add column if not exists set_by text;
alter table lpg_rates add column if not exists note text;
alter table lpg_rates add column if not exists created_at timestamptz;
alter table lpg_rates enable row level security;

create table if not exists coach_questions (
  id text primary key,
  business_id text,
  user_id text,
  question text,
  qkey text,
  route text,
  answered boolean,
  count integer,
  last_asked text,
  created_at timestamptz
);
alter table coach_questions add column if not exists business_id text;
alter table coach_questions add column if not exists user_id text;
alter table coach_questions add column if not exists question text;
alter table coach_questions add column if not exists qkey text;
alter table coach_questions add column if not exists route text;
alter table coach_questions add column if not exists answered boolean;
alter table coach_questions add column if not exists count integer;
alter table coach_questions add column if not exists last_asked text;
alter table coach_questions add column if not exists created_at timestamptz;
alter table coach_questions enable row level security;

create table if not exists coach_taught (
  id text primary key,
  business_id text,
  question text,
  answer text,
  route text,
  created_by text,
  created_at timestamptz
);
alter table coach_taught add column if not exists business_id text;
alter table coach_taught add column if not exists question text;
alter table coach_taught add column if not exists answer text;
alter table coach_taught add column if not exists route text;
alter table coach_taught add column if not exists created_by text;
alter table coach_taught add column if not exists created_at timestamptz;
alter table coach_taught enable row level security;

create table if not exists login_sessions (
  id text primary key,
  business_id text,
  user_id text,
  user_name text,
  role text,
  last_seen text,
  signed_out text,
  ended text,
  created_at timestamptz
);
alter table login_sessions add column if not exists business_id text;
alter table login_sessions add column if not exists user_id text;
alter table login_sessions add column if not exists user_name text;
alter table login_sessions add column if not exists role text;
alter table login_sessions add column if not exists last_seen text;
alter table login_sessions add column if not exists signed_out text;
alter table login_sessions add column if not exists ended text;
alter table login_sessions add column if not exists created_at timestamptz;
alter table login_sessions enable row level security;

create table if not exists order_requests (
  id text primary key,
  business_id text,
  party_id text,
  party_name text,
  source text,
  status text,
  items text,
  note text,
  raw_text text,
  order_id text,
  decided_by text,
  reason text,
  created_at timestamptz
);
alter table order_requests add column if not exists business_id text;
alter table order_requests add column if not exists party_id text;
alter table order_requests add column if not exists party_name text;
alter table order_requests add column if not exists source text;
alter table order_requests add column if not exists status text;
alter table order_requests add column if not exists items text;
alter table order_requests add column if not exists note text;
alter table order_requests add column if not exists raw_text text;
alter table order_requests add column if not exists order_id text;
alter table order_requests add column if not exists decided_by text;
alter table order_requests add column if not exists reason text;
alter table order_requests add column if not exists created_at timestamptz;
alter table order_requests enable row level security;

create table if not exists customer_rules (
  id text primary key,
  business_id text,
  party_id text,
  product_id text,
  product_name text,
  on_hand numeric,
  min_qty numeric,
  restock_every text,
  restock_qty numeric,
  next_due date,
  last_alert text,
  created_at timestamptz
);
alter table customer_rules add column if not exists business_id text;
alter table customer_rules add column if not exists party_id text;
alter table customer_rules add column if not exists product_id text;
alter table customer_rules add column if not exists product_name text;
alter table customer_rules add column if not exists on_hand numeric;
alter table customer_rules add column if not exists min_qty numeric;
alter table customer_rules add column if not exists restock_every text;
alter table customer_rules add column if not exists restock_qty numeric;
alter table customer_rules add column if not exists next_due date;
alter table customer_rules add column if not exists last_alert text;
alter table customer_rules add column if not exists created_at timestamptz;
alter table customer_rules enable row level security;

create table if not exists hr_employees (
  id text primary key,
  business_id text,
  full_name text,
  designation text,
  phone text,
  join_date date,
  monthly_salary numeric,
  user_id text,
  active boolean,
  created_at timestamptz
);
alter table hr_employees add column if not exists business_id text;
alter table hr_employees add column if not exists full_name text;
alter table hr_employees add column if not exists designation text;
alter table hr_employees add column if not exists phone text;
alter table hr_employees add column if not exists join_date date;
alter table hr_employees add column if not exists monthly_salary numeric;
alter table hr_employees add column if not exists user_id text;
alter table hr_employees add column if not exists active boolean;
alter table hr_employees add column if not exists created_at timestamptz;
alter table hr_employees enable row level security;

create table if not exists attendance (
  id text primary key,
  business_id text,
  employee_id text,
  day date,
  status text,
  overtime_hours numeric,
  note text,
  created_at timestamptz
);
alter table attendance add column if not exists business_id text;
alter table attendance add column if not exists employee_id text;
alter table attendance add column if not exists day date;
alter table attendance add column if not exists status text;
alter table attendance add column if not exists overtime_hours numeric;
alter table attendance add column if not exists note text;
alter table attendance add column if not exists created_at timestamptz;
alter table attendance enable row level security;

create table if not exists payroll_runs (
  id text primary key,
  business_id text,
  month text,
  status text,
  total_net numeric,
  created_by text,
  created_at timestamptz
);
alter table payroll_runs add column if not exists business_id text;
alter table payroll_runs add column if not exists month text;
alter table payroll_runs add column if not exists status text;
alter table payroll_runs add column if not exists total_net numeric;
alter table payroll_runs add column if not exists created_by text;
alter table payroll_runs add column if not exists created_at timestamptz;
alter table payroll_runs enable row level security;

create table if not exists payroll_lines (
  id text primary key,
  business_id text,
  run_id text,
  employee_id text,
  name text,
  base_salary numeric,
  days_in_month integer,
  absent_days numeric,
  paid_leave_days numeric,
  overtime_hours numeric,
  deduction numeric,
  overtime_pay numeric,
  bonus numeric,
  advance numeric,
  net numeric,
  note text,
  created_at timestamptz
);
alter table payroll_lines add column if not exists business_id text;
alter table payroll_lines add column if not exists run_id text;
alter table payroll_lines add column if not exists employee_id text;
alter table payroll_lines add column if not exists name text;
alter table payroll_lines add column if not exists base_salary numeric;
alter table payroll_lines add column if not exists days_in_month integer;
alter table payroll_lines add column if not exists absent_days numeric;
alter table payroll_lines add column if not exists paid_leave_days numeric;
alter table payroll_lines add column if not exists overtime_hours numeric;
alter table payroll_lines add column if not exists deduction numeric;
alter table payroll_lines add column if not exists overtime_pay numeric;
alter table payroll_lines add column if not exists bonus numeric;
alter table payroll_lines add column if not exists advance numeric;
alter table payroll_lines add column if not exists net numeric;
alter table payroll_lines add column if not exists note text;
alter table payroll_lines add column if not exists created_at timestamptz;
alter table payroll_lines enable row level security;

create table if not exists quotations (
  id text primary key,
  business_id text,
  number text,
  party_id text,
  party_name text,
  items text,
  notes text,
  valid_until date,
  status text,
  order_id text,
  created_by text,
  created_at timestamptz
);
alter table quotations add column if not exists business_id text;
alter table quotations add column if not exists number text;
alter table quotations add column if not exists party_id text;
alter table quotations add column if not exists party_name text;
alter table quotations add column if not exists items text;
alter table quotations add column if not exists notes text;
alter table quotations add column if not exists valid_until date;
alter table quotations add column if not exists status text;
alter table quotations add column if not exists order_id text;
alter table quotations add column if not exists created_by text;
alter table quotations add column if not exists created_at timestamptz;
alter table quotations enable row level security;

create table if not exists customer_prices (
  id text primary key,
  business_id text,
  party_id text,
  product_id text,
  price numeric,
  created_at timestamptz
);
alter table customer_prices add column if not exists business_id text;
alter table customer_prices add column if not exists party_id text;
alter table customer_prices add column if not exists product_id text;
alter table customer_prices add column if not exists price numeric;
alter table customer_prices add column if not exists created_at timestamptz;
alter table customer_prices enable row level security;

create table if not exists recurring_orders (
  id text primary key,
  business_id text,
  party_id text,
  party_name text,
  items text,
  every text,
  next_run date,
  last_run date,
  active boolean,
  created_at timestamptz
);
alter table recurring_orders add column if not exists business_id text;
alter table recurring_orders add column if not exists party_id text;
alter table recurring_orders add column if not exists party_name text;
alter table recurring_orders add column if not exists items text;
alter table recurring_orders add column if not exists every text;
alter table recurring_orders add column if not exists next_run date;
alter table recurring_orders add column if not exists last_run date;
alter table recurring_orders add column if not exists active boolean;
alter table recurring_orders add column if not exists created_at timestamptz;
alter table recurring_orders enable row level security;

create table if not exists notifications (
  id text primary key,
  business_id text,
  user_id text,
  kind text,
  title text,
  body text,
  entity text,
  entity_id text,
  is_read boolean,
  created_at timestamptz
);
alter table notifications add column if not exists business_id text;
alter table notifications add column if not exists user_id text;
alter table notifications add column if not exists kind text;
alter table notifications add column if not exists title text;
alter table notifications add column if not exists body text;
alter table notifications add column if not exists entity text;
alter table notifications add column if not exists entity_id text;
alter table notifications add column if not exists is_read boolean;
alter table notifications add column if not exists created_at timestamptz;
alter table notifications enable row level security;

create table if not exists bank_lines (
  id text primary key,
  business_id text,
  day date,
  description text,
  amount numeric,
  status text,
  payment_id text,
  created_at timestamptz
);
alter table bank_lines add column if not exists business_id text;
alter table bank_lines add column if not exists day date;
alter table bank_lines add column if not exists description text;
alter table bank_lines add column if not exists amount numeric;
alter table bank_lines add column if not exists status text;
alter table bank_lines add column if not exists payment_id text;
alter table bank_lines add column if not exists created_at timestamptz;
alter table bank_lines enable row level security;

create table if not exists supplier_bills (
  id text primary key,
  business_id text,
  party_id text,
  party_name text,
  bill_number text,
  bill_date date,
  due_date date,
  amount numeric,
  paid numeric,
  status text,
  note text,
  last_notified text,
  created_at timestamptz
);
alter table supplier_bills add column if not exists business_id text;
alter table supplier_bills add column if not exists party_id text;
alter table supplier_bills add column if not exists party_name text;
alter table supplier_bills add column if not exists bill_number text;
alter table supplier_bills add column if not exists bill_date date;
alter table supplier_bills add column if not exists due_date date;
alter table supplier_bills add column if not exists amount numeric;
alter table supplier_bills add column if not exists paid numeric;
alter table supplier_bills add column if not exists status text;
alter table supplier_bills add column if not exists note text;
alter table supplier_bills add column if not exists last_notified text;
alter table supplier_bills add column if not exists created_at timestamptz;
alter table supplier_bills enable row level security;

create table if not exists reminder_log (
  id text primary key,
  business_id text,
  party_id text,
  party_name text,
  channel text,
  level text,
  amount numeric,
  created_by text,
  created_at timestamptz
);
alter table reminder_log add column if not exists business_id text;
alter table reminder_log add column if not exists party_id text;
alter table reminder_log add column if not exists party_name text;
alter table reminder_log add column if not exists channel text;
alter table reminder_log add column if not exists level text;
alter table reminder_log add column if not exists amount numeric;
alter table reminder_log add column if not exists created_by text;
alter table reminder_log add column if not exists created_at timestamptz;
alter table reminder_log enable row level security;

create table if not exists budgets (
  id text primary key,
  business_id text,
  category text,
  monthly_limit numeric,
  last_alert text,
  created_at timestamptz
);
alter table budgets add column if not exists business_id text;
alter table budgets add column if not exists category text;
alter table budgets add column if not exists monthly_limit numeric;
alter table budgets add column if not exists last_alert text;
alter table budgets add column if not exists created_at timestamptz;
alter table budgets enable row level security;

create table if not exists warehouses (
  id text primary key,
  business_id text,
  name text,
  kind text,
  is_default boolean,
  active boolean,
  created_at timestamptz
);
alter table warehouses add column if not exists business_id text;
alter table warehouses add column if not exists name text;
alter table warehouses add column if not exists kind text;
alter table warehouses add column if not exists is_default boolean;
alter table warehouses add column if not exists active boolean;
alter table warehouses add column if not exists created_at timestamptz;
alter table warehouses enable row level security;

create table if not exists stock_counts (
  id text primary key,
  business_id text,
  number text,
  warehouse_id text,
  status text,
  note text,
  created_by text,
  posted_at timestamptz,
  created_at timestamptz
);
alter table stock_counts add column if not exists business_id text;
alter table stock_counts add column if not exists number text;
alter table stock_counts add column if not exists warehouse_id text;
alter table stock_counts add column if not exists status text;
alter table stock_counts add column if not exists note text;
alter table stock_counts add column if not exists created_by text;
alter table stock_counts add column if not exists posted_at timestamptz;
alter table stock_counts add column if not exists created_at timestamptz;
alter table stock_counts enable row level security;

create table if not exists stock_count_lines (
  id text primary key,
  business_id text,
  count_id text,
  product_id text,
  product_name text,
  expected numeric,
  counted numeric,
  reason text,
  created_at timestamptz
);
alter table stock_count_lines add column if not exists business_id text;
alter table stock_count_lines add column if not exists count_id text;
alter table stock_count_lines add column if not exists product_id text;
alter table stock_count_lines add column if not exists product_name text;
alter table stock_count_lines add column if not exists expected numeric;
alter table stock_count_lines add column if not exists counted numeric;
alter table stock_count_lines add column if not exists reason text;
alter table stock_count_lines add column if not exists created_at timestamptz;
alter table stock_count_lines enable row level security;

create table if not exists batch_info (
  id text primary key,
  business_id text,
  product_id text,
  batch text,
  expiry_date date,
  mfg_date date,
  last_alert text,
  created_at timestamptz
);
alter table batch_info add column if not exists business_id text;
alter table batch_info add column if not exists product_id text;
alter table batch_info add column if not exists batch text;
alter table batch_info add column if not exists expiry_date date;
alter table batch_info add column if not exists mfg_date date;
alter table batch_info add column if not exists last_alert text;
alter table batch_info add column if not exists created_at timestamptz;
alter table batch_info enable row level security;

create table if not exists import_batches (
  id text primary key,
  business_id text,
  kind text,
  ids text,
  summary text,
  undone boolean,
  created_at timestamptz
);
alter table import_batches add column if not exists business_id text;
alter table import_batches add column if not exists kind text;
alter table import_batches add column if not exists ids text;
alter table import_batches add column if not exists summary text;
alter table import_batches add column if not exists undone boolean;
alter table import_batches add column if not exists created_at timestamptz;
alter table import_batches enable row level security;

create table if not exists activities (
  id text primary key,
  business_id text,
  title text,
  due_date date,
  party_name text,
  done boolean,
  created_by text,
  created_at timestamptz
);
alter table activities add column if not exists business_id text;
alter table activities add column if not exists title text;
alter table activities add column if not exists due_date date;
alter table activities add column if not exists party_name text;
alter table activities add column if not exists done boolean;
alter table activities add column if not exists created_by text;
alter table activities add column if not exists created_at timestamptz;
alter table activities enable row level security;

create table if not exists agent_policies (
  id text primary key,
  business_id text,
  agents_enabled boolean,
  llm_mode text,
  redact_names boolean,
  auto_freeze_orders boolean,
  max_llm_calls_per_day integer,
  updated_by text,
  created_at timestamptz
);
alter table agent_policies add column if not exists business_id text;
alter table agent_policies add column if not exists agents_enabled boolean;
alter table agent_policies add column if not exists llm_mode text;
alter table agent_policies add column if not exists redact_names boolean;
alter table agent_policies add column if not exists auto_freeze_orders boolean;
alter table agent_policies add column if not exists max_llm_calls_per_day integer;
alter table agent_policies add column if not exists updated_by text;
alter table agent_policies add column if not exists created_at timestamptz;
alter table agent_policies enable row level security;
