////////////////////////////////////////////////////////////
//     pwrseq_vec_dim.c                                   //
//                                                        //
//     Supermicro Computer Confidential                   //
//                                                        //
//     Copyright (c) 2026 by Supermicro Computer          //
//     All rights reserved                                //
//                                                        //
////////////////////////////////////////////////////////////
#ifndef PWRSEQ_VEC_DIM_C
#define PWRSEQ_VEC_DIM_C

////////////////////////////////////////////////////////////
// Include File                                           //
////////////////////////////////////////////////////////////
#include "_user.h"

////////////////////////////////////////////////////////////
// Parameter Define                                       //
////////////////////////////////////////////////////////////
#define NR 2
#define NC 2

// A dimension above may be lowered (plain number, 1 up to the exported value).
// Reads beyond the current size return 0: check [r+1] references and active-low signals.
// Lowering the 2nd dimension renumbers the 2-D pin names (NAME_0, NAME_1, ...): update _user.h.

////////////////////////////////////////////////////////////
// Array Size Helpers                                     //
////////////////////////////////////////////////////////////
#define PWRSEQ_CELL(h_, l_, p_)        { .hi = {.cycle = h_}, .lo = {.cycle = l_}, .force = {.polar = p_} }
#define PWRSEQ_CELLS(n_, h_, l_, p_)   PWRSEQ_CELLS_I(n_, h_, l_, p_)
#define PWRSEQ_CELLS_I(n_, h_, l_, p_) PWRSEQ_CELLS_##n_(h_, l_, p_)
#define PWRSEQ_CELLS_1(h_, l_, p_)     PWRSEQ_CELL(h_, l_, p_)
#define PWRSEQ_CELLS_2(h_, l_, p_)     PWRSEQ_CELLS_1(h_, l_, p_), PWRSEQ_CELL(h_, l_, p_)
#define PWRSEQ_REPEAT(n_, ...)         PWRSEQ_REPEAT_I(n_, __VA_ARGS__)
#define PWRSEQ_REPEAT_I(n_, ...)       PWRSEQ_REPEAT_##n_(__VA_ARGS__)
#define PWRSEQ_REPEAT_1(...)           { __VA_ARGS__ }
#define PWRSEQ_REPEAT_2(...)           PWRSEQ_REPEAT_1(__VA_ARGS__), { __VA_ARGS__ }
#define PWRSEQ_PIN(b_, i_)             { b_##_##i_##_PORT, b_##_##i_##_BIT }
#define PWRSEQ_PINS(n_, b_)            PWRSEQ_PINS_I(n_, b_)
#define PWRSEQ_PINS_I(n_, b_)          PWRSEQ_PINS_##n_(b_)
#define PWRSEQ_PINS_1(b_)              PWRSEQ_PIN(b_, 0)
#define PWRSEQ_PINS_2(b_)              PWRSEQ_PINS_1(b_), PWRSEQ_PIN(b_, 1)
#define PWRSEQ_GRID(nr_, nc_, b_)      PWRSEQ_GRID_I(nr_, nc_, b_)
#define PWRSEQ_GRID_I(nr_, nc_, b_)    PWRSEQ_GRID_##nr_(nc_, b_)
#define PWRSEQ_GRID_1(nc_, b_)         { PWRSEQ_PINS(nc_, b_) }
#define PWRSEQ_GRID_2(nc_, b_)         PWRSEQ_GRID_1(nc_, b_), { PWRSEQ_ROW1(nc_, b_) }
#define PWRSEQ_ROW1(nc_, b_)           PWRSEQ_ROW1_I(nc_, b_)
#define PWRSEQ_ROW1_I(nc_, b_)         PWRSEQ_ROW1_##nc_(b_)
#define PWRSEQ_ROW1_1(b_)              PWRSEQ_PIN(b_, 1)
#define PWRSEQ_ROW1_2(b_)              PWRSEQ_PIN(b_, 2), PWRSEQ_PIN(b_, 3)

////////////////////////////////////////////////////////////
// Global Veriables Declare                               //
////////////////////////////////////////////////////////////
typedef struct
{
    pwrcell_t bus[NR][NC];
    pwrcell_t out[NR][NC];
    struct
    {
        UINT8 t_1us:1;
    }time_isr;
    struct
    {
        UINT8 t_1us:1;
    }time;
}_pwrseq_vec_dim_var;

_pwrseq_vec_dim_var pwrseq_vec_dim_var = {
    .bus = { PWRSEQ_REPEAT(NR, PWRSEQ_CELLS(NC, 8, 4, 0)) },
    .out = { PWRSEQ_REPEAT(NR, PWRSEQ_CELLS(NC, 8, 4, 0)) }
};

////////////////////////////////////////////////////////////
// pwrseq_vec_dim_Init()                                  //
//                                                        //
// Description: Variable Initialization                   //
//                                                        //
// Input:     None                                        //
//                                                        //
// Return:    None                                        //
////////////////////////////////////////////////////////////
void pwrseq_vec_dim_Init(void)
{
    for (UINT8 r = 0; r < NR; r++)
        for (UINT8 c = 0; c < NC; c++)
            pwrcell_Init(&pwrseq_vec_dim_var.bus[r][c]);
    for (UINT8 r = 0; r < NR; r++)
        for (UINT8 c = 0; c < NC; c++)
            pwrcell_Init(&pwrseq_vec_dim_var.out[r][c]);

    pwrseq_vec_dim_var.time_isr.t_1us = 0;
    pwrseq_vec_dim_var.time.t_1us     = 0;
}

void pwrseq_vec_dim_timer_1us_ISR(void)
{
    pwrseq_vec_dim_var.time_isr.t_1us = 1;
}

////////////////////////////////////////////////////////////
// GPIO Reference Table                                   //
////////////////////////////////////////////////////////////
typedef struct { GPIO_T* port; UINT32 pin; } pwrseq_gpio_ref_t;
static const pwrseq_gpio_ref_t bus_gpio[NR][NC] = { PWRSEQ_GRID(NR, NC, BUS) };
static const pwrseq_gpio_ref_t out_gpio[NR][NC] = { PWRSEQ_GRID(NR, NC, OUT) };

////////////////////////////////////////////////////////////
// Take Reduction Helpers                                 //
////////////////////////////////////////////////////////////
static UINT8 pwrseq_or_bus_level(UINT8 row_start, UINT8 row_n, UINT8 col_start, UINT8 col_n)
{
    UINT8 r, c;

    for (r = row_start; r < row_start + row_n && r < NR; r++)
    {
        for (c = col_start; c < col_start + col_n && c < NC; c++)
        {
            if (oemgpio_DI_Get(bus_gpio[r][c].port, bus_gpio[r][c].pin)) return 1;
        }
    }
    return 0;
}

void pwrseq_vec_dim_mainLoop(void)
{
UINT32 IRQ = m_oemsys_getIrq();

    if (pwrseq_vec_dim_var.time_isr.t_1us)
    {
        m_oemsys_IrqDis();
        pwrseq_vec_dim_var.time_isr.t_1us = 0;
        m_oemsys_setIrq(IRQ);
        pwrseq_vec_dim_var.time.t_1us = 1;
    }

    // Power cell handlers begin ////////////////////////////////////////////////////
    for (UINT8 r = 0; r < NR; r++)
    {
        for (UINT8 c = 0; c < NC; c++)
        {
            if (r == 0)
            {
                pwrseq_vec_dim_var.bus[r][c].hi.condition    = (1);
                pwrseq_vec_dim_var.bus[r][c].lo.condition    = 0;
                pwrseq_vec_dim_var.bus[r][c].force.condition = 0;
            }
            else
            {
                pwrseq_vec_dim_var.bus[r][c].hi.condition    = (0);
                pwrseq_vec_dim_var.bus[r][c].lo.condition    = 0;
                pwrseq_vec_dim_var.bus[r][c].force.condition = 0;
            }
        }
    }

    for (UINT8 r = 0; r < NR; r++)
    {
        for (UINT8 c = 0; c < NC; c++)
        {
            if (r == 0)
            {
                pwrseq_vec_dim_var.out[r][c].hi.condition    = (1);
                pwrseq_vec_dim_var.out[r][c].lo.condition    = 0;
                pwrseq_vec_dim_var.out[r][c].force.condition = 0;
            }
            else
            {
                pwrseq_vec_dim_var.out[r][c].hi.condition    = (pwrseq_or_bus_level(0, 1, 0, NC));
                pwrseq_vec_dim_var.out[r][c].lo.condition    = 0;
                pwrseq_vec_dim_var.out[r][c].force.condition = 0;
            }
        }
    }

    for (UINT8 r = 0; r < NR; r++)
        for (UINT8 c = 0; c < NC; c++)
            pwrcell_handle(&pwrseq_vec_dim_var.bus[r][c], pwrseq_vec_dim_var.time.t_1us, pwrseq_vec_dim_var.time.t_1us, bus_gpio[r][c].port, bus_gpio[r][c].pin);
    for (UINT8 r = 0; r < NR; r++)
        for (UINT8 c = 0; c < NC; c++)
            pwrcell_handle(&pwrseq_vec_dim_var.out[r][c], pwrseq_vec_dim_var.time.t_1us, pwrseq_vec_dim_var.time.t_1us, out_gpio[r][c].port, out_gpio[r][c].pin);
    // Power cell handlers end //////////////////////////////////////////////////////

    pwrseq_vec_dim_var.time.t_1us = 0;
}
#endif  //PWRSEQ_VEC_DIM_C
