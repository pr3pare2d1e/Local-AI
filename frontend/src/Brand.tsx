export function Brand() {
  return (
    <span className="brand" aria-label="LocalAI Operations">
      <svg aria-hidden="true" viewBox="0 0 40 40" fill="none">
        <rect width="40" height="40" rx="12" fill="#102e29" />
        <path
          d="M8 24 20 31 32 24M8 18.5 20 25.5 32 18.5"
          stroke="#aaf4cb"
          strokeWidth="2.4"
          strokeLinejoin="round"
        />
        <path d="m20 7.7 12.8 7.1L20 22 7.2 14.8Z" fill="#aaf4cb" />
      </svg>
      <b>LocalAI</b>
      <span className="brand-sep" />
      Operations
    </span>
  )
}

export function Illustration() {
  return (
    <svg className="diagram" viewBox="0 0 620 520" aria-hidden="true">
      <defs>
        <pattern id="grid" width="80" height="46" patternUnits="userSpaceOnUse">
          <path d="M0 0 80 46M0 46 80 0" fill="none" stroke="#76e7b3" strokeOpacity=".11" />
        </pattern>
        <linearGradient id="top" x1="0" x2="1" y1="0" y2=".6">
          <stop stopColor="#b9ffcf" />
          <stop offset="1" stopColor="#65d9ac" />
        </linearGradient>
        <linearGradient id="glass" x2="1" y2=".5">
          <stop stopColor="#275b50" />
          <stop offset="1" stopColor="#153b36" />
        </linearGradient>
        <linearGradient id="side">
          <stop stopColor="#2a6555" />
          <stop offset=".49" stopColor="#235e51" />
          <stop offset=".5" stopColor="#143f39" />
          <stop offset="1" stopColor="#12352f" />
        </linearGradient>
        <g id="tray">
          <path
            d="M-150 0v23q0 7 10 13L-16 108q16 9 32 0l124-72q10-6 10-13V0Z"
            fill="url(#side)"
            stroke="#74be9b"
          />
          <path
            d="M-140-11-16-83q16-9 32 0l124 72q20 11 0 23L16 84q-16 9-32 0l-124-72q-20-12 0-23Z"
            fill="url(#glass)"
            stroke="#87debb"
            strokeWidth="1.5"
          />
          <path d="m-116 34 42 24" stroke="#89f4bb" strokeWidth="3" strokeLinecap="round" />
          {[25, 35, 45].map(n => (
            <ellipse key={n} cx={n} cy={101 - n * 0.57} rx="2.1" ry="2.8" fill="#b6ffbd" />
          ))}
        </g>
        <g id="point">
          <circle r="12" fill="#78ebac" opacity=".15" />
          <circle r="4" fill="#b5ffcb" />
        </g>
      </defs>
      <rect width="620" height="520" fill="url(#grid)" />
      <g fill="none" stroke="#89eaba" strokeWidth="1.5" opacity=".8">
        <path d="m310 288 190 109 84-49M310 288 121 397 42 351M310 188 500 79l84 49M310 188 120 79 38 126" />
        <path d="m74 207 236 136 236-136M70 293 310 155l240 138M310 376v83" strokeDasharray="4 6" />
      </g>
      {[
        [584, 348],
        [42, 351],
        [584, 128],
        [38, 126],
        [74, 207],
        [546, 207],
        [70, 293],
        [550, 293],
        [310, 459],
      ].map(([x, y]) => (
        <use key={x + '-' + y} href="#point" x={x} y={y} />
      ))}
      <g transform="translate(310 293)">
        <use href="#tray" />
      </g>
      <g transform="translate(310 220)">
        <use href="#tray" />
      </g>
      <g transform="translate(310 147)">
        <use href="#tray" />
        <path
          d="M-140-11-16-83q16-9 32 0l124 72q20 11 0 23L16 84q-16 9-32 0l-124-72q-20-12 0-23Z"
          fill="url(#top)"
        />
        <g
          transform="matrix(1 .58 -1 .58 0 0)"
          stroke="#194d41"
          strokeWidth="7"
          strokeLinecap="round"
          fill="none"
          strokeLinejoin="round"
        >
          <path d="M-38 0h18l8-22 15 45 10-29 5 6h20" />
        </g>
      </g>
    </svg>
  )
}
