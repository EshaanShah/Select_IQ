// What the demo does and says. Captions are timed from the start of their clip, in seconds.
export const gallery = "Lethal Shooter";
export const target = 8;
export const brief =
  "Capture the energy of a basketball run: keep explosive finishes, clear faces, and bench reactions. " +
  "Favor varied angles and one decisive frame per play.";
/** The frame the photographer picks in each A/B pair. */
export const choices = ["DSC02680.JPG", "DSC02688.JPG", "DSC02690.JPG", "DSC02693.JPG", "DSC02695.JPG"];

/** The burst in the opening: consecutive frames of one dunk. */
export const burst = { gallery: "lethal-shooter", from: "DSC02687.JPG", to: "DSC02699.JPG" };
export const wall = { gallery: "uva-vs-mb" };

/** `at` is seconds into the scene, or the name of a moment capture.mjs marked. */
export const scenes = [
  { id: "pain", seconds: 15.5 },
  { id: "title", seconds: 6 },
  {
    clip: "import", step: 1, min: 15,
    captions: [
      { at: 0, text: "Import your JPEGs, or tap a sample gallery" },
      { at: "imported", text: "40 photos in. Your originals are never changed" },
    ],
  },
  {
    clip: "brief", step: 2, min: 13,
    captions: [
      { at: 0, text: "Describe the story in your own words" },
      { at: "target", text: "Then say how many photos you want: 8" },
    ],
  },
  {
    clip: "analyze", step: 3, min: 17,
    captions: [
      { at: 0, text: "OpenCLIP reads every photo on our own machine" },
      { at: "groq", text: "Groq reviews small contact sheets, batch by batch" },
    ],
  },
  {
    clip: "reading", step: 3, min: 17,
    captions: [
      { at: 0, text: "Your brief becomes things to favor and avoid" },
      { at: "notes", text: "The AI explains itself, photo by photo" },
      { at: "ranking", text: "Every rank comes with a reason" },
    ],
  },
  { id: "why", seconds: 10, step: 3, captions: [{ at: 0, text: "What it noticed, in its own words. You can overrule it" }] },
  {
    clip: "compare", step: 4, min: 17,
    captions: [
      { at: 0, text: "Five quick A/B choices teach it your taste" },
      { at: "third", text: "A photo that loses a pair can still make the cut" },
    ],
  },
  {
    clip: "proposal", step: 5, min: 16,
    captions: [
      { at: 0, text: "Ask for 8, get exactly 8" },
      { at: "proposed", text: "A label says which models really ran" },
      { at: "grid", text: "Same evidence and choices? The same 8, every time" },
    ],
  },
  {
    clip: "export", step: 6, min: 12,
    captions: [
      { at: 0, text: "You have the last word: remove, undo" },
      { at: "export", text: "Export the filenames for your editor" },
    ],
  },
  { id: "csv", seconds: 7, step: 6, captions: [{ at: 0, text: "40 photos in, a finished selection out" }] },
  { id: "how", seconds: 13 },
  { id: "end", seconds: 13 },
];
export const steps = ["Import", "Brief", "Analyze", "Compare", "Review", "Export"];
