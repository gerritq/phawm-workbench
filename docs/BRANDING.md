# PHAWM branding

The workbench uses the logo and colours displayed on the [PHAWM project website](https://phawm.org/), inspected on 4 December 2026. This is an implementation reference, not a separate official brand manual.

The [official logo PNG](https://phawm.org/wp-content/uploads/2024/07/FullLogoWhite.png) is copied unchanged to `static/phawm-logo.png`, preserving its aspect ratio and lettering. It appears on a white background in the navigation and report. It is included in the static demo, so displaying the logo does not require a request to the project website.

| Colour | Value | Use |
| --- | --- | --- |
| Website primary violet | `#2F2C4F` | Main text, links, primary buttons, focus outline |
| Website secondary violet | `#6D6C8F` | Secondary navigation and branding text |
| Lilac sampled from the logo | `#D293F9` | Active-navigation marker and decorative accents |
| Cyan sampled from the logo | `#7CD8F5` | Header accent and informational markers |

The primary and secondary values come from the website's Elementor colour settings. The lilac and cyan values are representative pixel colours in its gradient logo. Pale background tints are workbench adaptations. Pastel accents are used with dark text; they are not used as low-contrast body text on white. Warning, error, and helpful/harmful status colours retain their meanings.

Theme variables are in `static/styles.css`; the report has matching colours in `static/report.css`. The favicon is the existing workbench symbol recoloured to this palette. When refreshing the hosted demo, rebuild it with `python3 scripts/build_preview.py` and publish the generated files to `gh-pages`. The local Python server must be restarted after installing the new logo route.
