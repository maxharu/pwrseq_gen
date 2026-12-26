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
#define N_MAX 2
#define N     2

// Lower a dimension above (1..*_MAX); arrays stay at the exported size.
// Pin reads beyond the current size return 0: check [r+1] references and active-low signals.
#if N < 1 || N > N_MAX
#error "N must be 1..N_MAX"
#endif

////////////////////////////////////////////////////////////
// Global Veriables Declare                               //
////////////////////////////////////////////////////////////
typedef struct
{
    pwrcell_t vout[N_MAX];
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
    .vout[0] = { .hi = {.cycle = 8}, .lo = {.cycle = 4}, .force = {.polar = 0} },
    .vout[1] = { .hi = {.cycle = 8}, .lo = {.cycle = 4}, .force = {.polar = 0} }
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
static const pwrseq_gpio_ref_t vout_gpio[N_MAX] = { { VOUT_0_PORT, VOUT_0_BIT }, { VOUT_1_PORT, VOUT_1_BIT } };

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
