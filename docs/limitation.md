# Limitation: chart and infographic data is not extracted

## What OCR reads

The OCR step (`signalfeed ocr`) uses Docling to read text from PDFs and images.
It gives back text, headings, lists and tables. It does not read the data
inside a chart, a diagram or an infographic.

In the saved `.md` file, a chart or picture appears as a placeholder such as
`<!-- image -->`, or as its axis labels and title if Docling finds them as
text. The bar heights, pie slices, line points and candlestick open, high,
low and close values are not saved.

## Why we accept this for now

- Charts in a research report or a PPT are complementary. The main findings
  are in the report text, and often again in the concall transcript.
- A chart vision model adds a large model download, GPU memory, more run time
  and more failure points. This is not worth it while the text already has
  the same information.

## Impact

- The digest and the saved OCR text can miss numbers that appear only in a
  chart.
- A text search over the OCR files cannot find chart values.
- A reader of the `.md` file can see that a picture was there, but not what
  the picture showed.

## Future option

If chart data becomes necessary, Docling has a built-in option:

- `do_chart_extraction = True` reads bar, pie and line charts with IBM
  Granite Vision 4.1 4B and adds the data as CSV tables in the Markdown.
- Candlestick charts are not supported by that extractor. They need a general
  vision model (for example Qwen3-VL-8B) through `do_picture_description`.
- On an 8 GB GPU, use a 4-bit GGUF of Granite Vision through Ollama. The full
  precision model needs about 8.3 GB before the vision encoder.

Until then, this limitation is known and accepted.
