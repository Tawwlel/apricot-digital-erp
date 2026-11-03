-- =====================================================================
-- Phase 1 part 2: print data, letterheads, share tracking, registers
-- Runs after 20_quick_deal_and_khata.sql and reuses its data.
-- =====================================================================
\set ON_ERROR_STOP 1
\pset tuples_only on
\pset format unaligned

SELECT id AS biz_a FROM public.businesses WHERE name = 'Alpha Steel' \gset
SELECT id AS biz_b FROM public.businesses WHERE name = 'Beta Textiles' \gset

SET ROLE authenticated;
SELECT tests.login('00000000-0000-0000-0000-0000000000a3'); -- sales

SELECT id AS inv FROM public.submit_quick_deal(jsonb_build_object(
  'business_id', :'biz_a', 'client_ref', gen_random_uuid(), 'partner_name', 'Print Test Traders',
  'partner_phone', '03001112233', 'logistics_charge', 500, 'discount_amount', 100,
  'lines', jsonb_build_array(
    jsonb_build_object('product_name', 'MS Sheet 4x8', 'unit_of_measure', 'pcs', 'quantity', 10, 'unit_price', 8500),
    jsonb_build_object('product_name', 'Welding Rod', 'unit_of_measure', 'carton', 'quantity', 2, 'unit_price', 1200)))) \gset

-- Print data
SELECT public.document_for_print(:'inv') AS pj \gset
SELECT tests.ok((:'pj'::jsonb->'document'->>'grand_total')::numeric = 87800, 'print data carries the server total 85,000 + 2,400 + 500 - 100');
SELECT tests.ok(jsonb_array_length(:'pj'::jsonb->'lines') = 2, 'print data has both lines');
SELECT tests.ok((:'pj'::jsonb->'lines'->0->>'description') = 'MS Sheet 4x8', 'lines are in entry order');
SELECT tests.ok((:'pj'::jsonb->'business'->>'name') = 'Alpha Steel', 'print data has the business name');
SELECT tests.ok((:'pj'::jsonb->'partner'->>'phone_whatsapp') LIKE '%3001112233', 'print data has the WhatsApp number');
SELECT tests.ok((:'pj'::jsonb->>'partner_balance')::numeric = 87800, 'print data has the khata balance after this bill');
SELECT tests.ok((:'pj'::jsonb->'template') = 'null'::jsonb, 'no letterhead yet');

-- Letterhead: path must be inside the business folder
SELECT tests.throws($$SELECT public.save_pdf_template(jsonb_build_object('business_id','$$ || :'biz_a' || $$',
  'blank_pdf_path','$$ || :'biz_b' || $$/letterhead.pdf'))$$, 'business folder', 'letterhead outside own folder is refused');
SELECT tests.throws($$SELECT public.save_pdf_template(jsonb_build_object('business_id','$$ || :'biz_a' || $$',
  'blank_pdf_path','$$ || :'biz_a' || $$/letterhead.pdf','field_layout',jsonb_build_object('top',900)))$$,
  'out of range', 'silly margins are refused');
SELECT public.save_pdf_template(jsonb_build_object('business_id', :'biz_a',
  'blank_pdf_path', :'biz_a' || '/letterheads/v1.pdf', 'field_layout', jsonb_build_object('top', 150, 'bottom', 80))) AS t1 \gset
SELECT public.save_pdf_template(jsonb_build_object('business_id', :'biz_a',
  'blank_pdf_path', :'biz_a' || '/letterheads/v2.pdf', 'field_layout', jsonb_build_object('top', 170, 'bottom', 60))) AS t2 \gset
SELECT tests.ok((SELECT count(*) FROM public.pdf_templates WHERE business_id = :'biz_a' AND is_default AND deleted_at IS NULL) = 1,
  'only one default letterhead at a time');
SELECT tests.ok((public.current_pdf_template(:'biz_a')->>'id')::uuid = :'t2', 'newest letterhead is the default');
SELECT tests.ok((public.document_for_print(:'inv')->'template'->'field_layout'->>'top')::int = 170,
  'print data picks up the default letterhead and its margins');

-- Share tracking on a posted (frozen) document
SELECT public.mark_document_output(:'inv', 'whatsapp', :'biz_a' || '/invoices/' || :'inv' || '.pdf');
SELECT tests.ok((SELECT shared_whatsapp_at IS NOT NULL AND pdf_path LIKE '%/invoices/%' FROM public.documents WHERE id = :'inv'),
  'WhatsApp share and PDF path are recorded on a posted invoice');
SELECT tests.throws($$SELECT public.mark_document_output('$$ || :'inv' || $$', 'pdf', '$$ || :'biz_b' || $$/x.pdf')$$,
  'business id', 'PDF path in another business folder is refused');
SELECT tests.throws($$SELECT public.mark_document_output('$$ || :'inv' || $$', 'fax')$$, 'Unknown channel', 'unknown channel is refused');
SELECT tests.ok((SELECT grand_total = 87800 AND status = 'posted' FROM public.documents WHERE id = :'inv'),
  'recording output leaves the invoice itself untouched');

-- Register for Excel export
SELECT tests.ok((SELECT count(*) FROM public.document_register(:'biz_a', ARRAY['sale_invoice'], current_date, current_date)
                  WHERE document_id = :'inv' AND item_count = 2) = 1, 'sales register lists the invoice with its item count');
SELECT tests.throws($$SELECT * FROM public.document_register('$$ || :'biz_a' || $$', ARRAY['sale_invoice'], '2020-01-01', '2026-12-31')$$,
  'up to 400 days', 'register range is capped');

-- Warehouse can view print data but cannot change the letterhead
SELECT tests.login('00000000-0000-0000-0000-0000000000a4');
SELECT tests.ok(public.document_for_print(:'inv') IS NOT NULL, 'warehouse can print a document');
SELECT tests.throws($$SELECT public.clear_pdf_template('$$ || :'biz_a' || $$')$$, 'Not allowed', 'warehouse cannot remove the letterhead');

-- Other businesses see nothing
SELECT tests.login('00000000-0000-0000-0000-0000000000b1');
SELECT tests.throws($$SELECT public.document_for_print('$$ || :'inv' || $$')$$, 'Not allowed', 'other business cannot print the invoice');
SELECT tests.throws($$SELECT public.mark_document_output('$$ || :'inv' || $$', 'whatsapp')$$, 'Not allowed', 'other business cannot mark it shared');
SELECT tests.throws($$SELECT public.current_pdf_template('$$ || :'biz_a' || $$')$$, 'Not allowed', 'other business cannot read the letterhead');

-- CEO removes the letterhead
SELECT tests.login('00000000-0000-0000-0000-0000000000a1');
SELECT public.clear_pdf_template(:'biz_a');
SELECT tests.ok(public.current_pdf_template(:'biz_a') IS NULL, 'letterhead removed');

RESET ROLE;
\echo '✓ document output suite passed'
