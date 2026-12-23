/* Glyphs, picked and rasterized the way Xft does it (fontconfig, FreeType),
 * so the bar looks like the terminals under it. */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <fontconfig/fontconfig.h>
#include <ft2build.h>
#include FT_FREETYPE_H
#include FT_COLOR_H

#include "starter.h"

#define FONTS 32

typedef struct {
	FT_Face face;
	int flags;     /* for FT_Load_Glyph */
	int antialias;
	int cell;      /* every glyph's width in a monospaced font, or 0 */
	int ascent, height;
	double scale;  /* of a font that only has pictures, 1 otherwise */
} Font;

static FT_Library library;
static FcPattern *wanted;
static Font fonts[FONTS];
static int nfonts;

static FcPattern *
matching(FcPattern *pattern, double dpi)
{
	FcResult result;

	FcConfigSubstitute(NULL, pattern, FcMatchPattern);
	if (dpi > 0)
		FcPatternAddDouble(pattern, FC_DPI, dpi);
	FcDefaultSubstitute(pattern);
	return FcFontMatch(NULL, pattern, &result);
}

static int
load(Font *font, FcPattern *match)
{
	FcChar8 *file;
	FcBool on;
	double pixels = 12, wide;
	int index = 0, style = FC_HINT_FULL, spacing = FC_PROPORTIONAL, i, best = 0;
	FT_Face face;

	if (FcPatternGetString(match, FC_FILE, 0, &file) != FcResultMatch)
		return 0;
	FcPatternGetInteger(match, FC_INDEX, 0, &index);
	FcPatternGetDouble(match, FC_PIXEL_SIZE, 0, &pixels);
	if (FT_New_Face(library, (const char *)file, index, &face))
		return 0;
	memset(font, 0, sizeof *font);
	font->face = face;
	font->scale = 1;
	font->flags = FT_LOAD_DEFAULT;
	if (FT_HAS_COLOR(face))
		font->flags |= FT_LOAD_COLOR;
	font->antialias = FcPatternGetBool(match, FC_ANTIALIAS, 0, &on) != FcResultMatch || on;
	FcPatternGetInteger(match, FC_HINT_STYLE, 0, &style);
	if ((FcPatternGetBool(match, FC_HINTING, 0, &on) == FcResultMatch && !on) || style == FC_HINT_NONE)
		font->flags |= FT_LOAD_NO_HINTING;
	else if (!font->antialias)
		font->flags |= FT_LOAD_TARGET_MONO;
	else if (style == FC_HINT_SLIGHT)
		font->flags |= FT_LOAD_TARGET_LIGHT;
	if (FcPatternGetBool(match, FC_AUTOHINT, 0, &on) == FcResultMatch && on)
		font->flags |= FT_LOAD_FORCE_AUTOHINT;
	if (FcPatternGetBool(match, FC_EMBEDDED_BITMAP, 0, &on) == FcResultMatch && !on)
		font->flags |= FT_LOAD_NO_BITMAP;

	if (FT_IS_SCALABLE(face)) {
		if (FT_Set_Char_Size(face, (FT_F26Dot6)(pixels * 64), (FT_F26Dot6)(pixels * 64), 0, 0))
			goto fail;
	} else {
		/* only pictures: take the smallest that is large enough, else the largest */
		for (i = 1; i < face->num_fixed_sizes; i++) {
			double have = face->available_sizes[i].y_ppem / 64.0;
			double had = face->available_sizes[best].y_ppem / 64.0;
			if (had < pixels ? have > had : have >= pixels && have < had)
				best = i;
		}
		if (!face->num_fixed_sizes || FT_Select_Size(face, best))
			goto fail;
		wide = face->available_sizes[best].y_ppem / 64.0;
		if (wide > 0 && FT_HAS_COLOR(face))
			font->scale = pixels / wide;
	}
	font->ascent = (int)(face->size->metrics.ascender >> 6);
	font->height = (int)(face->size->metrics.height >> 6);
	if (font->scale != 1) {
		font->ascent = (int)lround(font->ascent * font->scale);
		font->height = (int)lround(font->height * font->scale);
	} else
		font->height = font->ascent - (int)(face->size->metrics.descender >> 6);
	FcPatternGetInteger(match, FC_SPACING, 0, &spacing);
	if (spacing >= FC_MONO && font->scale == 1)
		font->cell = (int)(face->size->metrics.max_advance >> 6);
	return 1;
fail:
	FT_Done_Face(face);
	return 0;
}

int
fontopen(const char *name, double dpi, int *ascent, int *height)
{
	FcPattern *pattern, *match;
	Font font;

	if (!library && (!FcInit() || FT_Init_FreeType(&library)))
		return 0;
	if (!(pattern = FcNameParse((const FcChar8 *)name)))
		return 0;
	if (dpi > 0)
		FcPatternAddDouble(pattern, FC_DPI, dpi);
	match = matching(FcPatternDuplicate(pattern), 0);
	if (!match || !load(&font, match)) {
		if (match)
			FcPatternDestroy(match);
		FcPatternDestroy(pattern);
		return 0;
	}
	FcPatternDestroy(match);
	while (nfonts)
		FT_Done_Face(fonts[--nfonts].face);
	if (wanted)
		FcPatternDestroy(wanted);
	wanted = pattern;
	fonts[nfonts++] = font;
	*ascent = font.ascent;
	*height = font.height;
	return 1;
}

/* Another font that has the character. */
static Font *
fallback(uint32_t c)
{
	FcPattern *pattern, *match;
	FcCharSet *set;
	Font font, *found = NULL;

	if (nfonts == FONTS)
		return NULL;
	pattern = FcPatternDuplicate(wanted);
	set = FcCharSetCreate();
	FcCharSetAddChar(set, c);
	FcPatternAddCharSet(pattern, FC_CHARSET, set);
	FcPatternAddBool(pattern, FC_SCALABLE, FcTrue);
	if ((match = matching(pattern, 0))) {
		if (load(&font, match)) {
			if (FT_Get_Char_Index(font.face, c)) {
				fonts[nfonts] = font;
				found = &fonts[nfonts++];
			} else
				FT_Done_Face(font.face);
		}
		FcPatternDestroy(match);
	}
	FcCharSetDestroy(set);
	FcPatternDestroy(pattern);
	return found;
}

static void
grey(const FT_Bitmap *b, Glyph *g)
{
	int x, y;

	for (y = 0; y < g->h; y++) {
		const unsigned char *row = b->buffer + y * b->pitch;
		for (x = 0; x < g->w; x++)
			g->pixels[y * g->w + x] = b->pixel_mode == FT_PIXEL_MODE_MONO
				? (row[x >> 3] >> (7 - (x & 7)) & 1) * 255 : row[x];
	}
}

/* A picture, shrunk by averaging what falls into each pixel. */
static void
picture(const FT_Bitmap *b, Glyph *g, double scale)
{
	int x, y, i, sx, sy;

	for (y = 0; y < g->h; y++)
		for (x = 0; x < g->w; x++) {
			int x0 = (int)(x / scale), x1 = (int)ceil((x + 1) / scale);
			int y0 = (int)(y / scale), y1 = (int)ceil((y + 1) / scale);
			unsigned int sum[4] = { 0 }, n = 0;

			if (x1 > (int)b->width) x1 = (int)b->width;
			if (y1 > (int)b->rows) y1 = (int)b->rows;
			for (sy = y0; sy < y1; sy++)
				for (sx = x0; sx < x1; sx++, n++)
					for (i = 0; i < 4; i++)
						sum[i] += b->buffer[sy * b->pitch + sx * 4 + i];
			for (i = 0; i < 4 && n; i++)
				g->pixels[(y * g->w + x) * 4 + i] = (unsigned char)((sum[i] + n / 2) / n);
		}
}

void
glyphread(uint32_t c, Glyph *g)
{
	Font *font = NULL;
	FT_GlyphSlot slot;
	FT_Bitmap *b;
	size_t size;
	int i;

	memset(g, 0, sizeof *g);
	for (i = 0; i < nfonts && !font; i++)
		if (FT_Get_Char_Index(fonts[i].face, c))
			font = &fonts[i];
	if (!font && nfonts && !(font = fallback(c)))
		font = &fonts[0];
	if (!font)
		return;
	g->ascent = font->ascent;
	g->height = font->height;
	g->advance = font->cell;
	if (FT_Load_Glyph(font->face, FT_Get_Char_Index(font->face, c), font->flags))
		return;
	slot = font->face->glyph;
	if (slot->format != FT_GLYPH_FORMAT_BITMAP
	&& FT_Render_Glyph(slot, font->antialias ? FT_RENDER_MODE_NORMAL : FT_RENDER_MODE_MONO))
		return;
	if (!font->cell)
		g->advance = (int)lround(slot->advance.x / 64.0 * font->scale);
	b = &slot->bitmap;
	if (!b->width || !b->rows
	|| (b->pixel_mode != FT_PIXEL_MODE_GRAY && b->pixel_mode != FT_PIXEL_MODE_MONO && b->pixel_mode != FT_PIXEL_MODE_BGRA))
		return;
	g->kind = b->pixel_mode == FT_PIXEL_MODE_BGRA ? 2 : 1;
	g->w = (int)b->width;
	g->h = (int)b->rows;
	g->left = slot->bitmap_left;
	g->top = slot->bitmap_top;
	if (g->kind == 2) {
		g->w = (int)ceil(b->width * font->scale);
		g->h = (int)ceil(b->rows * font->scale);
		g->left = (int)lround(slot->bitmap_left * font->scale);
		g->top = (int)lround(slot->bitmap_top * font->scale);
	}
	size = (size_t)g->w * (size_t)g->h * (g->kind == 2 ? 4 : 1);
	if (g->w > 512 || g->h > 512 || !(g->pixels = calloc(1, size))) {
		g->kind = 0;
		return;
	}
	if (g->kind == 2)
		picture(b, g, font->scale);
	else
		grey(b, g);
}
