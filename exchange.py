import base64
import binascii
import io
import zipfile
from xml.sax.saxutils import escape


def workbook_records(payload):
    from openpyxl import load_workbook

    try:
        raw = base64.b64decode(payload, validate=True)
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            parts = archive.infolist()
            if len(parts)>100 or sum(part.file_size for part in parts)>2_000_000:
                raise ValueError('The Excel workbook is too large.')
        workbook = load_workbook(io.BytesIO(raw), read_only=True, keep_links=False)
        try:
            sheet = workbook.worksheets[0]
            sheet.reset_dimensions()
            values = sheet.iter_rows(min_row=1,max_col=32,values_only=True)
            headers = [str(value).strip().lower() if value is not None else '' for value in next(values,())]
            columns = [header for header in headers if header]
            if not columns or len(set(columns))!=len(columns):
                raise ValueError('The first Excel row must have unique column names.')
            records = []
            for row in values:
                if not any(value is not None for value in row):
                    continue
                if len(records)>=200:
                    raise ValueError('Import up to 200 bills at a time.')
                records.append({key: str(value) if value is not None else '' for key,value in zip(headers,row) if key})
            return records
        finally:
            workbook.close()
    except (binascii.Error,zipfile.BadZipFile,KeyError,IndexError,OSError,TypeError,ValueError) as error:
        raise ValueError('Choose a valid .xlsx workbook with a header row and up to 200 bills.') from error


def sales_pdf(brand, start, end, generated, headers, records, total):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle

    stream = io.BytesIO()
    page_size = landscape(A4)
    doc = SimpleDocTemplate(stream, pagesize=page_size, leftMargin=30, rightMargin=30,
                            topMargin=34,bottomMargin=38,title=f'{brand} Sales Register')
    styles = getSampleStyleSheet()
    cell_style = ParagraphStyle('ReportCell', fontName='Helvetica', fontSize=7, leading=9,
                                splitLongWords=True, textColor=colors.HexColor('#18322d'))
    label_style = ParagraphStyle('ReportHeading', parent=cell_style,fontName='Helvetica-Bold',textColor=colors.white)
    grid = [[Paragraph(escape(str(v)),label_style) for v in headers]]
    grid += [[Paragraph(escape(str(v)),cell_style) for v in row] for row in records]
    report_table = LongTable(grid, colWidths=[25,53,51,60,54,60,47,48,47,47,47,47,49,48,53],repeatRows=1)
    report_table.setStyle(TableStyle([
        ('BACKGROUND',(0,0),(-1,0),colors.HexColor('#075c49')),
        ('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,colors.HexColor('#edf6f1')]),
        ('VALIGN',(0,0),(-1,-1),'TOP'),('BOTTOMPADDING',(0,0),(-1,-1),6),
    ]))
    def footer(canvas, document):
        canvas.setFont('Helvetica',8)
        canvas.setFillColor(colors.HexColor('#537068'))
        canvas.drawString(30,21,f'Generated {generated} · Asia/Kolkata')
        canvas.drawRightString(page_size[0]-30,21,f'Page {document.page}')

    doc.build([Paragraph(escape(f'{brand} | Sales Register'),styles['Title']),
               Paragraph(escape(f'{start} to {end} · {len(records)} sales · Net sales {total}'),styles['Normal']),
               Spacer(1,14),report_table],onFirstPage=footer,onLaterPages=footer)
    return stream.getvalue()


def receipt_pdf(brand, bill, sale_id, business_day, branch, counter, items, totals):
    """Generate a retail transaction record, not a tax invoice."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A5
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle

    stream = io.BytesIO()
    document = SimpleDocTemplate(stream, pagesize=A5, leftMargin=25, rightMargin=25,
                                 topMargin=30, bottomMargin=30, title=f'{brand} Sale Receipt {sale_id}')
    styles = getSampleStyleSheet()
    text = lambda value: Paragraph(escape(str(value)), styles['BodyText'])
    heading = ParagraphStyle('Receipt header', parent=styles['BodyText'], fontName='Helvetica-Bold',
                             textColor=colors.white)
    story = [Paragraph(escape(f'{brand} | Sale Receipt'), styles['Title']),
             text(f'Bill: {bill} | Sale ID: {sale_id}'),
             text(f'Date: {business_day} | Branch: {branch} | Counter: {counter}'),
             Spacer(1, 12)]
    if items:
        grid = [[Paragraph(label, heading) for label in ['SKU','Item','Qty','Unit price','Amount']]]
        grid += [[text(value) for value in line] for line in items]
        listing = LongTable(grid, colWidths=[56,107,33,70,75], repeatRows=1)
        listing.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#075c49')),
                                     ('VALIGN',(0,0),(-1,-1),'TOP'),
                                     ('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,colors.HexColor('#edf6f1')])]))
        story.extend([listing,Spacer(1,10)])
    else:
        story.extend([text('No item breakdown was entered for this sale.'),Spacer(1,10)])
    story += [text(f'{label}: {amount}') for label, amount in totals]
    story += [Spacer(1,12), text('Transaction record. Not a GST tax invoice. Credit shown is the original allocation, not confirmation of later collection.')]
    document.build(story)
    return stream.getvalue()
