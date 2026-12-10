<template>
  <div class="expedition-map" aria-hidden="true">
    <svg viewBox="0 0 500 272" fill="none" focusable="false">
      <defs>
        <pattern id="expedition-grid" width="46" height="46" patternUnits="userSpaceOnUse">
          <path d="M42 0h4v4 M0 42v4h4" stroke="#80c5d5" stroke-opacity=".24" />
        </pattern>
      </defs>
      <path fill="url(#expedition-grid)" d="M0 0h500v272H0z" />
      <g fill="#c2e7f8">
        <circle cx="27" cy="50" r="1.3" /><circle cx="71" cy="213" r="1" />
        <circle cx="112" cy="26" r="1" /><circle cx="128" cy="251" r="1.6" />
        <circle cx="187" cy="86" r="1.3" /><circle cx="231" cy="237" r="1" />
        <circle cx="297" cy="35" r="1.4" /><circle cx="346" cy="193" r="1.2" />
        <circle cx="390" cy="17" r="1" /><circle cx="415" cy="232" r="1" />
        <circle cx="448" cy="122" r="1" /><circle cx="484" cy="60" r="1.5" />
      </g>
      <g transform="rotate(-17 269 137)" stroke="#7db7cc">
        <ellipse cx="269" cy="137" rx="245" ry="79" opacity=".43" />
        <ellipse cx="269" cy="137" rx="178" ry="57" opacity=".3" stroke-dasharray="4 6" />
      </g>
      <g transform="rotate(19 269 137)" stroke="#c0d9dd">
        <ellipse cx="269" cy="137" rx="186" ry="89" opacity=".27" />
      </g>
      <path d="m13 191 61-26 58 14 42-46m196-22 19-24 44-8 49-40" stroke="#91c8dc" opacity=".47" />
      <g stroke="#8ccad6" fill="#172b43">
        <circle cx="74" cy="165" r="3" /><circle cx="132" cy="179" r="4.5" />
        <circle cx="389" cy="87" r="3" /><circle cx="482" cy="39" r="2.5" />
      </g>
      <g transform="translate(433 79)" stroke="#efc17b">
        <circle r="9" opacity=".65" /><path d="M0-4 4 0 0 4-4 0Z" fill="#ffd797" />
        <path d="M0-16v3m0 26v3m13-16h3m-32 0h3" />
      </g>
      <g transform="translate(130 54)" stroke="#c5e3ee">
        <path d="M-4 0h8M0-4v8" /><circle r="1.2" fill="#e5f5ff" />
      </g>
    </svg>
    <img class="expedition-probe" src="../assets/expedition-probe.webp" width="752" height="426" alt="" />
  </div>
</template>
