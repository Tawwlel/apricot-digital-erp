-- =====================================================================
-- 1100 Document output: print data, letterhead templates, share tracking,
--      and the date-range register used for Excel exports.
-- =====================================================================
-- PDFs are drawn on the device (pdf-lib) so they work offline and on the
-- desktop app. The server's job is to hand over one consistent snapshot of
-- the document and to record what happened to it (saved, shared, exported).

-- Everything needed to draw one document, in one round trip.
CREATE OR REPLACE FUNCTION public.document_for_print(p_document uuid)
RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  d documents%ROWTYPE;
  result jsonb;
BEGIN
  SELECT * INTO d FROM documents WHERE id = p_document AND deleted_at IS NULL;
  IF NOT FOUND OR NOT app.is_member(d.business_id) THEN
    RAISE EXCEPTION 'Not allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;

  SELECT jsonb_build_object(
    'document', jsonb_build_object(
      'id', d.id, 'doc_type', d.doc_type, 'doc_number', d.doc_number, 'status', d.status,
      'tax_mode', d.tax_mode, 'issue_date', d.issue_date, 'due_date', d.due_date, 'eta_date', d.eta_date,
      'logistics_type', d.logistics_type, 'logistics_charge', d.logistics_charge, 'bilty_number', d.bilty_number,
      'discount_amount', d.discount_amount, 'shortage_deduction', d.shortage_deduction,
      'subtotal_amount', d.subtotal_amount, 'tax_total', d.tax_total, 'grand_total', d.grand_total,
      'notes', d.notes, 'cancel_reason', d.cancel_reason, 'pdf_path', d.pdf_path,
      'shared_whatsapp_at', d.shared_whatsapp_at, 'exported_at', d.exported_at),
    'lines', coalesce((
      SELECT jsonb_agg(jsonb_build_object(
               'line_no', l.line_no, 'description', l.description_snapshot, 'brand', l.brand_snapshot,
               'unit_of_measure', l.unit_of_measure, 'quantity', l.quantity, 'unit_price', l.unit_price,
               'discount_amount', l.discount_amount, 'tax_rate_percent', l.tax_rate_percent,
               'line_total', l.line_total, 'tax_amount', l.tax_amount, 'batch_code', l.batch_code)
             ORDER BY l.line_no, l.created_at)
        FROM document_lines l WHERE l.document_id = d.id), '[]'::jsonb),
    'business', (
      SELECT jsonb_build_object('id', b.id, 'name', b.name, 'city', b.city, 'ntn', b.ntn, 'strn', b.strn,
                                'phone', b.settings->>'phone', 'address', b.settings->>'address')
        FROM businesses b WHERE b.id = d.business_id),
    'partner', (
      SELECT jsonb_build_object('id', p.id, 'name', coalesce(d.partner_name_snapshot, p.name),
                                'phone_whatsapp', p.phone_whatsapp, 'area_location', p.area_location,
                                'city', p.city, 'ntn', p.ntn, 'strn', p.strn)
        FROM trade_partners p WHERE p.id = d.partner_id),
    -- Running khata balance after everything posted so far (positive = they owe us).
    'partner_balance', (
      SELECT coalesce(sum(l.debit - l.credit), 0)
        FROM journal_lines l JOIN ledger_accounts a ON a.id = l.account_id
       WHERE l.partner_id = d.partner_id AND a.subtype IN ('receivable','payable')),
    'template', (
      SELECT jsonb_build_object('id', t.id, 'name', t.name, 'blank_pdf_path', t.blank_pdf_path,
                                'field_layout', t.field_layout, 'font_size', t.font_size)
        FROM pdf_templates t
       WHERE t.business_id = d.business_id AND t.deleted_at IS NULL
         AND (t.id = d.pdf_template_id
              OR (d.pdf_template_id IS NULL AND t.is_default AND d.doc_type = ANY (t.doc_types)))
       ORDER BY (t.id = d.pdf_template_id) DESC
       LIMIT 1)
  ) INTO result;
  RETURN result;
END $$;

-- Record that a document was saved as PDF, shared or exported.
-- The PDF must live under the document's own business folder.
CREATE OR REPLACE FUNCTION public.mark_document_output(p_document uuid, p_channel text, p_pdf_path text DEFAULT NULL)
RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  d documents%ROWTYPE;
BEGIN
  SELECT * INTO d FROM documents WHERE id = p_document AND deleted_at IS NULL;
  IF NOT FOUND OR NOT app.is_member(d.business_id) THEN
    RAISE EXCEPTION 'Not allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF p_channel NOT IN ('pdf','whatsapp','email','excel','print') THEN
    RAISE EXCEPTION 'Unknown channel %', p_channel;
  END IF;
  IF p_pdf_path IS NOT NULL AND app.path_business(p_pdf_path) IS DISTINCT FROM d.business_id THEN
    RAISE EXCEPTION 'PDF path must start with the business id' USING ERRCODE = 'insufficient_privilege';
  END IF;

  UPDATE documents SET
    pdf_path           = coalesce(p_pdf_path, pdf_path),
    shared_whatsapp_at = CASE WHEN p_channel = 'whatsapp' THEN now() ELSE shared_whatsapp_at END,
    shared_email_at    = CASE WHEN p_channel = 'email'    THEN now() ELSE shared_email_at END,
    exported_at        = CASE WHEN p_channel IN ('excel','pdf','print') THEN now() ELSE exported_at END
  WHERE id = d.id;
END $$;

-- Save a letterhead. The newest default replaces the previous default.
CREATE OR REPLACE FUNCTION public.save_pdf_template(p_payload jsonb)
RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  v_business uuid := (p_payload->>'business_id')::uuid;
  v_path text := p_payload->>'blank_pdf_path';
  v_layout jsonb := coalesce(p_payload->'field_layout', '{}'::jsonb);
  v_default boolean := coalesce((p_payload->>'is_default')::boolean, true);
  v_id uuid;
BEGIN
  PERFORM app.require_role(v_business, ARRAY['co_ceo','sales_buyer']);
  IF v_path IS NULL OR app.path_business(v_path) IS DISTINCT FROM v_business THEN
    RAISE EXCEPTION 'Letterhead file must be uploaded to the business folder' USING ERRCODE = 'insufficient_privilege';
  END IF;
  -- Margins in PDF points (1/72 inch); keep them sane so text never falls off the page.
  IF coalesce((v_layout->>'top')::numeric, 0) NOT BETWEEN 0 AND 400
     OR coalesce((v_layout->>'bottom')::numeric, 0) NOT BETWEEN 0 AND 300 THEN
    RAISE EXCEPTION 'Margins are out of range';
  END IF;

  IF v_default THEN
    UPDATE pdf_templates SET is_default = false
     WHERE business_id = v_business AND is_default AND deleted_at IS NULL;
  END IF;

  INSERT INTO pdf_templates (business_id, name, doc_types, blank_pdf_path, page_width_pt, page_height_pt,
                             field_layout, font_size, is_default)
  VALUES (v_business,
          coalesce(nullif(trim(p_payload->>'name'), ''), 'Company Letterhead'),
          coalesce((SELECT array_agg(x) FROM jsonb_array_elements_text(p_payload->'doc_types') x),
                   ARRAY['sale_invoice','quotation','purchase_order','purchase_invoice','credit_note','debit_note']),
          v_path,
          (p_payload->>'page_width_pt')::numeric, (p_payload->>'page_height_pt')::numeric,
          v_layout,
          coalesce((p_payload->>'font_size')::int, 10),
          v_default)
  RETURNING id INTO v_id;
  RETURN v_id;
END $$;

CREATE OR REPLACE FUNCTION public.current_pdf_template(p_business uuid)
RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF NOT app.is_member(p_business) THEN
    RAISE EXCEPTION 'Not allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN (SELECT jsonb_build_object('id', t.id, 'name', t.name, 'blank_pdf_path', t.blank_pdf_path,
                                    'field_layout', t.field_layout, 'font_size', t.font_size)
            FROM pdf_templates t
           WHERE t.business_id = p_business AND t.is_default AND t.deleted_at IS NULL);
END $$;

-- Remove the letterhead (documents go back to the plain Apricot layout).
CREATE OR REPLACE FUNCTION public.clear_pdf_template(p_business uuid)
RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  PERFORM app.require_role(p_business, ARRAY['co_ceo','sales_buyer']);
  UPDATE pdf_templates SET is_default = false, deleted_at = now()
   WHERE business_id = p_business AND is_default AND deleted_at IS NULL;
END $$;

-- Sales or purchase register for a date range (Excel export, day totals).
CREATE OR REPLACE FUNCTION public.document_register(p_business uuid, p_doc_types text[], p_from date, p_to date)
RETURNS TABLE (document_id uuid, doc_type text, doc_number text, status text, issue_date date,
               partner_name text, item_count int, subtotal_amount numeric, tax_total numeric,
               logistics_charge numeric, discount_amount numeric, grand_total numeric)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF NOT app.is_member(p_business) THEN
    RAISE EXCEPTION 'Not allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF p_to < p_from OR p_to - p_from > 400 THEN
    RAISE EXCEPTION 'Pick a date range of up to 400 days';
  END IF;
  RETURN QUERY
    SELECT d.id, d.doc_type, d.doc_number, d.status, d.issue_date,
           coalesce(d.partner_name_snapshot, p.name),
           (SELECT count(*)::int FROM document_lines l WHERE l.document_id = d.id),
           d.subtotal_amount, d.tax_total, d.logistics_charge, d.discount_amount, d.grand_total
      FROM documents d LEFT JOIN trade_partners p ON p.id = d.partner_id
     WHERE d.business_id = p_business AND d.deleted_at IS NULL AND d.status <> 'draft'
       AND d.doc_type = ANY (p_doc_types)
       AND d.issue_date BETWEEN p_from AND p_to
     ORDER BY d.issue_date, d.doc_number;
END $$;

REVOKE EXECUTE ON FUNCTION public.document_for_print(uuid), public.mark_document_output(uuid, text, text),
  public.save_pdf_template(jsonb), public.current_pdf_template(uuid), public.clear_pdf_template(uuid),
  public.document_register(uuid, text[], date, date) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.document_for_print(uuid), public.mark_document_output(uuid, text, text),
  public.save_pdf_template(jsonb), public.current_pdf_template(uuid), public.clear_pdf_template(uuid),
  public.document_register(uuid, text[], date, date) TO authenticated, service_role;
