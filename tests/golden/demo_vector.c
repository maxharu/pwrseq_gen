////////////////////////////////////////////////////////////
//     pwrseq_vec.c                                       //
//                                                        //
//     Supermicro Computer Confidential                   //
//                                                        //
//     Copyright (c) 2026 by Supermicro Computer          //
//     All rights reserved                                //
//                                                        //
////////////////////////////////////////////////////////////
#ifndef PWRSEQ_VEC_C
#define PWRSEQ_VEC_C

////////////////////////////////////////////////////////////
// Include File                                           //
////////////////////////////////////////////////////////////
#include "_user.h"

////////////////////////////////////////////////////////////
// Parameter Define                                       //
////////////////////////////////////////////////////////////
#define N 2

// A dimension above may be lowered (plain number, 1 up to the exported value).
// Reads beyond the current size return 0: check [r+1] references and active-low signals.

////////////////////////////////////////////////////////////
// Array Size Helpers                                     //
////////////////////////////////////////////////////////////
#define PWRSEQ_CELL(h_, l_, p_)        { .hi = {.cycle = h_}, .lo = {.cycle = l_}, .force = {.polar = p_} }
#define PWRSEQ_CELLS(n_, h_, l_, p_)   PWRSEQ_CELLS_I(n_, h_, l_, p_)
#define PWRSEQ_CELLS_I(n_, h_, l_, p_) PWRSEQ_CELLS_##n_(h_, l_, p_)
#define PWRSEQ_CELLS_1(h_, l_, p_)     PWRSEQ_CELL(h_, l_, p_)
#define PWRSEQ_CELLS_2(h_, l_, p_)     PWRSEQ_CELLS_1(h_, l_, p_), PWRSEQ_CELL(h_, l_, p_)
#define PWRSEQ_PIN(b_, i_)             { b_##_##i_##_PORT, b_##_##i_##_BIT }
#define PWRSEQ_PINS(n_, b_)            PWRSEQ_PINS_I(n_, b_)
#define PWRSEQ_PINS_I(n_, b_)          PWRSEQ_PINS_##n_(b_)
#define PWRSEQ_PINS_1(b_)              PWRSEQ_PIN(b_, 0)
#define PWRSEQ_PINS_2(b_)              PWRSEQ_PINS_1(b_), PWRSEQ_PIN(b_, 1)

////////////////////////////////////////////////////////////
// Global Veriables Declare                               //
////////////////////////////////////////////////////////////
typedef struct
{
    pwrcell_t vout[N];
    struct
    {
        UINT8 t_1us:1;
    }time_isr;
    struct
    {
        UINT8 t_1us:1;
    }time;
}_pwrseq_vec_var;

_pwrseq_vec_var pwrseq_vec_var = {
    .vout = { PWRSEQ_CELLS(N, 8, 4, 0) }
};

////////////////////////////////////////////////////////////
// pwrseq_vec_Init()                                      //
//                                                        //
// Description: Variable Initialization                   //
//                                                        //
// Input:     None                                        //
//                                                        //
// Return:    None                                        //
////////////////////////////////////////////////////////////
void pwrseq_vec_Init(void)
{
    for (UINT8 r = 0; r < N; r++)
        pwrcell_Init(&pwrseq_vec_var.vout[r]);

    pwrseq_vec_var.time_isr.t_1us = 0;
    pwrseq_vec_var.time.t_1us     = 0;
}

void pwrseq_vec_timer_1us_ISR(void)
{
    pwrseq_vec_var.time_isr.t_1us = 1;
}

////////////////////////////////////////////////////////////
// GPIO Reference Table                                   //
////////////////////////////////////////////////////////////
typedef struct { GPIO_T* port; UINT32 pin; } pwrseq_gpio_ref_t;
static const pwrseq_gpio_ref_t vout_gpio[N] = { PWRSEQ_PINS(N, VOUT) };

void pwrseq_vec_mainLoop(void)
{
UINT32 IRQ = m_oemsys_getIrq();

    if (pwrseq_vec_var.time_isr.t_1us)
    {
        m_oemsys_IrqDis();
        pwrseq_vec_var.time_isr.t_1us = 0;
        m_oemsys_setIrq(IRQ);
        pwrseq_vec_var.time.t_1us = 1;
    }

    // Power cell handlers begin ////////////////////////////////////////////////////
    for (UINT8 r = 0; r < N; r++)
    {
        pwrseq_vec_var.vout[r].hi.condition    = (oemgpio_DI_Get(EN));
        pwrseq_vec_var.vout[r].lo.condition    = 0;
        pwrseq_vec_var.vout[r].force.condition = 0;
    }

    for (UINT8 r = 0; r < N; r++)
        pwrcell_handle(&pwrseq_vec_var.vout[r], pwrseq_vec_var.time.t_1us, pwrseq_vec_var.time.t_1us, vout_gpio[r].port, vout_gpio[r].pin);
    // Power cell handlers end //////////////////////////////////////////////////////

    pwrseq_vec_var.time.t_1us = 0;
}
#endif  //PWRSEQ_VEC_C
